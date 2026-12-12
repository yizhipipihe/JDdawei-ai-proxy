#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
京东 AI 医生（laputa.jd.com / AIRobotInquiryNew）本地反代 + OpenAI 兼容层
零第三方依赖，只吃标准库。python jd_doctor_proxy.py 即可跑。

它同时提供三样东西：

  1) http://127.0.0.1:8899/
     反代后的 AI 医生 H5。页面、JS、业务接口全部经本地转发，
     并注入 fetch/XHR/EventSource URL 改写钩子，解决跨域与 Cookie 注入问题。
     打开就能用（前提是 config 里有有效登录态）。

  2) http://127.0.0.1:8899/v1/chat/completions
     标准 OpenAI 格式，stream 与非 stream 都支持。
     内部转换成 chatbot-api.jd.com/sse/api/stream 的 POST + SSE 请求。

  3) http://127.0.0.1:8899/v1/models

关键接口（从 app-entry-setup.js 逆向得到）：
    POST https://chatbot-api.jd.com/sse/api/stream
    headers: sourceType: h5 / accept: text/event-stream / x-requested-with
    body:    {query:{content,customJsonData}, streamChatId, channel,
              screenRecordId, screenItemId, userUa}
    pin 由网关从 Cookie 里的 thor / pin 解出，不能手工伪造。

登录态获取：浏览器打开 m.jd.com 登录 → F12 → Network → 任一请求 →
复制请求头里的整条 Cookie（含 thor、pin），填进 /admin 页面。
"""

import http.client
import json
import os
import random
import re
import ssl
import string
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlsplit

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("JD_PROXY_CONFIG") or os.path.join(BASE_DIR, "config.json")
CHAT_UI_PATH = os.path.join(BASE_DIR, "chat_ui.html")

PAGE_HOST = "laputa.jd.com"
PAGE_PATH = "/AIRobotInquiryNew/pages/index/index"
SSE_HOST = "chatbot-api.jd.com"
SSE_PATH = "/sse/api/stream"
DEFAULT_QUERY = (
    "jdreactkey=JDReactAIRobotInquiry&jdreactapp=JDReactAIRobotInquiry"
    "&transparentenable=true&disableReuse=true&needLogin=true"
    "&screenItemId=174&biz=OSD&hy_entry=Share_AIDoc"
)

# 允许被 /__up/ 转发的上游（防开放代理）
ALLOW_SUFFIX = (".jd.com", ".healthjd.com", ".360buyimg.com", ".3.cn")

# 页面检测到自己在 loopback（127.0.0.1）时，会走 hostBeta 测试网关，
# 那个网关对真实账号返回 500，页面就永远卡在骨架屏。
# 这里把 beta 请求改打到正式网关，请求体和参数完全一致。
HOST_REWRITE = {
    "beta-api.healthjd.com": "api.m.jd.com",
    "chatbot-api-yf.jd.com": "chatbot-api.jd.com",
    "chatbot-api-yf.healthjd.com": "chatbot-api.healthjd.com",
}

TIMEOUT = 300
CHUNK = 4096

# 页面初始化时会创建会话，sid 必须来自那里（随机值一律 9999）。
# 反代在转发初始化请求的响应里顺手把它抓下来，OpenAI 层直接复用。
SESSION = {"sid": None}
SID_HINT_FIDS = ("getScreenBaseInfo", "excuteFassScript", "screenInfo")
SID_RE = re.compile(rb'"screenRecordId"\s*:\s*(\d{6,})')

DEFAULT_CONFIG = {
    "host": "127.0.0.1",
    "port": 8899,
    # 浏览器登录京东后复制过来的整条 Cookie。空 = 未登录，页面会要求登录
    "jd_cookie": "",
    "screen_item_id": 174,
    "user_ua": "ios",
    "verify_ssl": False,          # 本机有抓包代理时保持 False
    "openai_model_name": "jd-ai-doctor",
    "merge_history": True,        # 多轮对话时把历史拼进单次 query
    "local_api_keys": [],         # 给 /v1 用；空 = 不校验
}


def save_config(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


def load_config():
    # 文件不存在时只用内存默认值，不写盘——首次保存配置时才创建文件
    if not os.path.exists(CONFIG_PATH):
        return json.loads(json.dumps(DEFAULT_CONFIG))
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    for k, v in DEFAULT_CONFIG.items():
        cfg.setdefault(k, v)
    return cfg


def mask(s):
    if not s:
        return ""
    return s[:12] + "..." + s[-6:] if len(s) > 24 else "已设置"


def cookie_pin(ck):
    """从 Cookie 串里取京东账号 pin。"""
    for part in (ck or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k.strip() in ("pin", "pt_pin") and v.strip():
            try:
                return unquote(v.strip())
            except Exception:
                return v.strip()
    return ""


def cfg_public(cfg):
    """给页面用的配置视图：Cookie 打码，并带上账号。"""
    c = dict(cfg)
    c["jd_cookie"] = mask(cfg.get("jd_cookie"))
    c["jd_cookie_set"] = bool(cfg.get("jd_cookie"))
    c["jd_pin"] = cookie_pin(cfg.get("jd_cookie") or "")
    return c


def ssl_ctx(cfg):
    if cfg.get("verify_ssl"):
        return ssl.create_default_context()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def upstream(host, path, method="GET", body=None, headers=None, cfg=None, timeout=TIMEOUT):
    """返回 (status, ctype, resp_obj)。调用方负责 close。"""
    url = "https://" + host + path
    h = {
        "User-Agent": ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                       "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"),
        "Accept-Encoding": "identity",
    }
    if cfg and cfg.get("jd_cookie"):
        h["Cookie"] = cfg["jd_cookie"]
    if headers:
        for k, v in headers.items():
            if k.lower() in ("host", "content-length", "connection", "accept-encoding"):
                continue
            h[k] = v
    if body is not None:
        h.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        r = urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx(cfg or {}))
        return r.status, r.headers.get("Content-Type", "application/octet-stream"), r
    except urllib.error.HTTPError as e:
        return e.code, (e.headers.get("Content-Type") if e.headers else "application/json"), e


def read_all(resp):
    try:
        return resp.read()
    except Exception:
        return b""
    finally:
        try:
            resp.close()
        except Exception:
            pass


HOOK = r"""<script>(function(){
var MAP=[['https://chatbot-api.jd.com','/__up/chatbot-api.jd.com'],
['https://chatbot-api.healthjd.com','/__up/chatbot-api.healthjd.com'],
['//chatbot-api.jd.com','/__up/chatbot-api.jd.com'],
['//chatbot-api.healthjd.com','/__up/chatbot-api.healthjd.com'],
['https://api.m.jd.com','/__up/api.m.jd.com'],
['//api.m.jd.com','/__up/api.m.jd.com'],
['https://beta-api.healthjd.com','/__up/beta-api.healthjd.com'],
['https://laputa.jd.com',''],['//laputa.jd.com',''],
['https://plogin.m.jd.com','/__up/plogin.m.jd.com'],
['//plogin.m.jd.com','/__up/plogin.m.jd.com']];
function rw(u){try{u=String(u);}catch(e){return u;}
 for(var i=0;i<MAP.length;i++){var a=MAP[i][0],b=MAP[i][1];
  if(u.indexOf(a)===0)return b+u.slice(a.length);}return u;}
try{var of=window.fetch;window.fetch=function(i,o){
 if(typeof i==='string'){i=rw(i);}
 else if(i&&i.url){var n=rw(i.url);if(n!==i.url){try{i=new Request(n,i);}catch(e){}}}
 return of.call(this,i,o);};}catch(e){}
try{var oo=XMLHttpRequest.prototype.open;
 XMLHttpRequest.prototype.open=function(m,u){try{arguments[1]=rw(u);}catch(e){}
 return oo.apply(this,arguments);};}catch(e){}
try{if(window.EventSource){var OE=window.EventSource;
 window.EventSource=new Proxy(OE,{construct:function(t,a){
  try{a[0]=rw(a[0]);}catch(e){}
  return new t(a[0],a[1]);}});}}catch(e){}
window.__JD_LOCAL_PROXY__=1;
})();</script>"""


def rewrite_html(raw, cfg):
    s = raw.decode("utf-8", "replace")
    # 同源化：页面自身域名引用改成相对路径
    s = s.replace("https://laputa.jd.com", "").replace("//laputa.jd.com", "")
    # 注入 URL 改写钩子（必须早于业务 JS）
    if "<head>" in s:
        s = s.replace("<head>", "<head>" + HOOK, 1)
    else:
        s = HOOK + s
    return s.encode("utf-8")


def norm_content(c):
    """Anthropic 的 content 可以是字符串，也可以是 block 数组。统一成字符串。"""
    if c is None:
        return ""
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        parts = []
        for b in c:
            if isinstance(b, str):
                parts.append(b)
            elif isinstance(b, dict):
                if b.get("type") in ("text", None) and isinstance(b.get("text"), str):
                    parts.append(b["text"])
        return "".join(parts)
    return str(c)


def norm_messages(msgs):
    out = []
    for m in msgs:
        if not isinstance(m, dict):
            continue
        out.append({"role": m.get("role") or "user",
                    "content": norm_content(m.get("content"))})
    return out


def pick_image(msgs):
    """抽图片 URL。只看最后一条 user 消息——历史轮次的图不该重复发。"""
    target = None
    for m in reversed(msgs):
        if (m.get("role") or "user") == "user":
            target = m
            break
    if not target:
        return None, None
    c = target.get("content")
    if not isinstance(c, list):
        return None, None
    for b in c:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        u = None
        if t == "image_url":
            iu = b.get("image_url")
            if isinstance(iu, dict):
                u = iu.get("url")
            elif isinstance(iu, str):
                u = iu
        elif t == "image":
            src = b.get("source") or {}
            if isinstance(src, dict):
                if src.get("type") == "base64":
                    return None, ("图片只支持公网 http(s) 地址。base64 内联会被京东网关拒绝（9999），"
                                  "请先把图片传到任意公网图床，再用 https URL 传入。")
                u = src.get("url")
        if not u:
            continue
        if u.startswith("data:"):
            return None, ("图片只支持公网 http(s) 地址。data:base64 内联会被京东网关拒绝（9999），"
                          "请先上传到公网图床再传 URL。")
        if u.startswith("http://") or u.startswith("https://"):
            return u, None
    return None, None


def est_tokens(s):
    return max(1, len(s or "") // 2)


def pick_delta(obj, state):
    """从 JD 的 SSE 事件里抽出文本增量。兼容全量覆盖与增量两种下发方式。"""
    if not isinstance(obj, dict):
        return ""
    # 进度卡片 / 附件不是正文，丢掉（否则"正在分析您的问题"会混进回答）
    rt = obj.get("responseType")
    if rt and rt != "text":
        return ""
    text = None

    for k in ("text", "content", "delta", "answer"):
        v = obj.get(k)
        if isinstance(v, str) and v:
            text = v
            break
        if isinstance(v, dict):
            for kk in ("content", "text"):
                if isinstance(v.get(kk), str) and v[kk]:
                    text = v[kk]
                    break
            if text:
                break

    if text is None:
        ch = obj.get("choices")
        if isinstance(ch, list) and ch:
            d = ch[0].get("delta") or ch[0].get("message") or {}
            if isinstance(d, dict):
                text = d.get("content") or d.get("reasoning_content")
        data = obj.get("data")
        if text is None and isinstance(data, dict):
            text = data.get("text") or data.get("content")

    if not isinstance(text, str) or not text:
        return ""

    # 全量 vs 增量判定
    prev = state.get("full", "")
    if text.startswith(prev) and len(text) >= len(prev):
        delta = text[len(prev):]
        state["full"] = text
        return delta
    state["full"] = prev + text
    return text


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "JDDocProxy/1.0"

    def log_message(self, fmt, *a):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % a))

    def log_request(self, *a):
        pass

    def handle(self):
        # 浏览器刷新/预连接会直接掐断 TCP，标准库会把 traceback 打到 stderr 刷屏
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError,
                BrokenPipeError, TimeoutError):
            self.close_connection = True


    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PUT,DELETE,OPTIONS")

    def out_json(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.cors()
        self.end_headers()
        self.wfile.write(raw)

    def out_raw(self, code, raw, ctype, extra_headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.cors()
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def browser_cookies(self, cfg):
        """把服务端 Cookie 同步到浏览器 127.0.0.1 域，让页面 JS 的登录判断也通过。"""
        out = []
        for part in (cfg.get("jd_cookie") or "").split(";"):
            part = part.strip()
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
            if not k or any(c in k for c in " \t\r\n") or any(c in v for c in "\r\n"):
                continue
            out.append(("Set-Cookie", "%s=%s; Path=/; SameSite=Lax" % (k, v)))
        return out

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def auth_ok(self, cfg):
        keys = [k for k in (cfg.get("local_api_keys") or []) if k]
        if not keys:
            return True
        a = self.headers.get("Authorization") or ""
        t = a[7:].strip() if a.lower().startswith("bearer ") else (self.headers.get("X-Api-Key") or "")
        return t in keys

    def is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")


    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        p = urlsplit(self.path).path
        try:
            cfg = load_config()
            if p == "/" or p.startswith(PAGE_PATH):
                return self.serve_page(cfg)
            if p == "/admin":
                return self.out_raw(200, ADMIN.encode(), "text/html; charset=utf-8")
            if p in ("/chat", "/ui", "/index.html"):
                if os.path.exists(CHAT_UI_PATH):
                    with open(CHAT_UI_PATH, "rb") as f:
                        return self.out_raw(200, f.read(), "text/html; charset=utf-8")
                return self.out_json(404, {"error": {"message": "chat_ui.html 缺失"}})
            if p == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if p == "/healthz":
                return self.out_json(200, {
                    "ok": True,
                    "cookie": bool(cfg.get("jd_cookie")),
                    "pin": cookie_pin(cfg.get("jd_cookie") or ""),
                    "model": cfg.get("openai_model_name"),
                    "sid": SESSION.get("sid") or cfg.get("screen_record_id") or 0,
                })
            if p == "/admin/config":
                return self.out_json(200, cfg_public(cfg))
            if p == "/v1/models":
                if not self.auth_ok(cfg):
                    return self.out_json(401, {"error": {"message": "invalid local api key"}})
                return self.out_json(200, {"object": "list", "data": [{
                    "id": cfg.get("openai_model_name") or "jd-ai-doctor",
                    "object": "model", "created": 0, "owned_by": "jd"}]})
            if p.startswith("/__up/"):
                return self.serve_upstream("GET", cfg)
            if p.startswith("/v1/"):
                return self.out_json(404, {"error": {"message": "unsupported endpoint " + p}})
            return self.serve_static(cfg, p)
        except Exception as e:  # noqa: BLE001
            self.out_json(500, {"error": {"message": "%s: %s" % (type(e).__name__, e)}})

    def do_POST(self):
        p = urlsplit(self.path).path
        try:
            cfg = load_config()
            if p == "/admin/config":
                if not self.is_local():
                    return self.out_json(403, {"error": {"message": "仅限本机"}})
                return self.save_admin(cfg)
            if p == "/v1/chat/completions":
                if not self.auth_ok(cfg):
                    return self.out_json(401, {"error": {"message": "invalid local api key",
                                                         "type": "invalid_request_error"}})
                return self.openai_chat(cfg)
            if p == "/v1/messages":
                if not self.auth_ok(cfg):
                    return self.out_json(401, {"type": "error", "error": {
                        "type": "authentication_error", "message": "invalid x-api-key"}})
                return self.anthropic_messages(cfg)
            if p.startswith("/__up/"):
                return self.serve_upstream("POST", cfg)
            self.out_json(404, {"error": {"message": "not found " + p}})
        except Exception as e:  # noqa: BLE001
            self.out_json(500, {"error": {"message": "%s: %s" % (type(e).__name__, e)}})


    def serve_page(self, cfg):
        q = urlsplit(self.path).query or DEFAULT_QUERY
        path = PAGE_PATH + ("?" + q if q else "")
        status, ctype, resp = upstream(PAGE_HOST, path, cfg=cfg)
        raw = read_all(resp)
        if status != 200:
            return self.out_raw(status, raw, ctype or "text/plain")
        self.out_raw(200, rewrite_html(raw, cfg), "text/html; charset=utf-8",
                     extra_headers=self.browser_cookies(cfg))

    def serve_static(self, cfg, path):
        status, ctype, resp = upstream(PAGE_HOST, path + ("?" + urlsplit(self.path).query
                                                          if urlsplit(self.path).query else ""), cfg=cfg)
        raw = read_all(resp)
        if (ctype or "").startswith("text/html"):
            raw = rewrite_html(raw, cfg)
        self.out_raw(status, raw, ctype or "application/octet-stream")


    def serve_upstream(self, method, cfg):
        rest = self.path[len("/__up/"):]
        host, _, path_tail = rest.partition("/")
        host = host.split("?")[0]
        path = "/" + path_tail
        if not (host.endswith(ALLOW_SUFFIX) or host in ("localhost",)):
            return self.out_json(403, {"error": {"message": "host not allowed: " + host}})

        data = self.body() if method == "POST" else None
        hdrs = {}
        for k, v in self.headers.items():
            if k.lower() in ("host", "cookie", "content-length", "connection",
                             "accept-encoding", "origin", "referer"):
                continue
            hdrs[k] = v
        hdrs["Origin"] = "https://" + PAGE_HOST
        hdrs["Referer"] = "https://" + PAGE_HOST + "/"

        real_host = HOST_REWRITE.get(host, host)
        if real_host != host:
            self.log_message("rewrite %s -> %s", host, real_host)
        status, ctype, resp = upstream(real_host, path, method, data, hdrs, cfg)

        # 初始化接口的响应里带着真实会话 sid，顺手抓走存进 config
        if status == 200 and any(f in path for f in SID_HINT_FIDS):
            raw = read_all(resp)
            m = SID_RE.search(raw)
            if m:
                sid = int(m.group(1))
                if SESSION.get("sid") != sid:
                    SESSION["sid"] = sid
                    cfg["screen_record_id"] = sid
                    save_config(cfg)
                    self.log_message("captured sid=%d -> config.json", sid)
            return self.out_raw(200, raw, ctype or "application/json")

        # SSE / 流式一律边读边写
        if "event-stream" in (ctype or "") or method == "POST":
            return self.pipe(resp, status, ctype)
        self.pipe(resp, status, ctype)

    def pipe(self, resp, status, ctype):
        self.send_response(status)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.cors()
        self.end_headers()
        self.close_connection = True

        reader = getattr(resp, "read1", None) or resp.read
        n = 0
        try:
            while True:
                try:
                    c = reader(CHUNK)
                except http.client.IncompleteRead as e:
                    c = e.partial
                    if c:
                        self.wfile.write(b"%X\r\n" % len(c) + c + b"\r\n")
                    break
                if not c:
                    break
                n += len(c)
                self.wfile.write(b"%X\r\n" % len(c) + c + b"\r\n")
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            try:
                resp.close()
            except Exception:
                pass


    def openai_chat(self, cfg):
        raw = self.body()
        try:
            req = json.loads(raw.decode("utf-8"))
        except Exception:
            return self.out_json(400, {"error": {"message": "invalid JSON body"}})

        msgs = req.get("messages") or []
        if not msgs:
            return self.out_json(400, {"error": {"message": "'messages' is required"}})

        if not cfg.get("jd_cookie"):
            return self.out_json(401, {"error": {
                "message": "未配置京东登录态：打开 /admin 填入 Cookie（含 thor/pin）",
                "type": "auth_error"}})

        question = self.build_query(msgs, cfg)

        img_url, img_err = pick_image(msgs)
        if img_err:
            return self.out_json(400, {"error": {"message": img_err,
                                                 "type": "invalid_request_error"}})

        ok, resp, err = self._ask_jd(cfg, question, self.stream_id(req), img_url)
        if not ok:
            missing = "会话 ID" in err
            return self.out_json(400 if missing else 502, {"error": {
                "message": err,
                "type": "session_missing" if missing else "upstream_error"}})

        cid = "chatcmpl-" + rid(24)
        created = int(time.time())
        model = req.get("model") or cfg.get("openai_model_name") or "jd-ai-doctor"
        want_stream = bool(req.get("stream"))

        if not want_stream:
            text = self.collect(resp)
            return self.out_json(200, {
                "id": cid, "object": "chat.completion", "created": created, "model": model,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": text}}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            })

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.cors()
        self.end_headers()
        self.close_connection = True

        state = {"full": ""}

        def emit(delta, finish=None):
            chunk = {"id": cid, "object": "chat.completion.chunk", "created": created,
                     "model": model, "choices": [{"index": 0, "delta": delta,
                                                  "finish_reason": finish}]}
            p = ("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode()
            self.wfile.write(b"%X\r\n" % len(p) + p + b"\r\n")
            self.wfile.flush()

        try:
            emit({"role": "assistant", "content": ""})
            for obj in self.iter_sse(resp):
                d = pick_delta(obj, state)
                if d:
                    emit({"content": d})
            emit({}, "stop")
            end = b"data: [DONE]\n\n"
            self.wfile.write(b"%X\r\n" % len(end) + end + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            try:
                resp.close()
            except Exception:
                pass


    def anth_err(self, code, msg, typ="invalid_request_error"):
        self.out_json(code, {"type": "error", "error": {"type": typ, "message": msg}})

    def _ask_jd(self, cfg, question, chat_id, img_url=None):
        """统一的京东上游调用。返回 (ok, resp, err_msg)"""
        sid = SESSION.get("sid") or cfg.get("screen_record_id") or 0
        try:
            sid = int(sid)
        except Exception:
            sid = 0
        if not sid:
            return False, None, ("还没有会话 ID。先用浏览器打开一次 "
                                 "http://127.0.0.1:8899/ 让页面初始化。")
        q = {"content": question or "",
             "type": "image" if img_url else "text",
             "customJsonData": "{}"}
        if img_url:
            q["url"] = img_url
        body = {
            "sid": sid,
            "screenRecordId": sid,
            "query": q,
            "streamChatId": chat_id,
            "channel": "",
            "screenItemId": int(cfg.get("screen_item_id") or 174),
            "userUa": cfg.get("user_ua") or "ios",
        }
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "sourceType": "h5",
            "x-requested-with": "XMLHttpRequest",
            "Origin": "https://" + PAGE_HOST,
            "Referer": "https://" + PAGE_HOST + "/",
        }
        status, ctype, resp = upstream(SSE_HOST, SSE_PATH, "POST", data, hdrs, cfg)
        if os.environ.get("JD_DEBUG"):
            sys.stderr.write("[ask] %s\n" % data.decode("utf-8", "replace")[:400])
            sys.stderr.write("[ask] status=%s ctype=%s\n" % (status, ctype))
        if status != 200 or "event-stream" not in (ctype or ""):
            err = read_all(resp)[:600].decode("utf-8", "replace")
            return False, None, "上游返回 HTTP %s %s" % (status, err)
        return True, resp, None

    def anthropic_messages(self, cfg):
        try:
            req = json.loads(self.body().decode("utf-8") or "{}")
        except Exception:
            return self.anth_err(400, "invalid JSON body")

        msgs = norm_messages(req.get("messages") or [])
        sp = norm_content(req.get("system"))
        if sp:
            msgs = [{"role": "system", "content": sp}] + msgs
        if not msgs:
            return self.anth_err(400, "messages is required")
        if not cfg.get("jd_cookie"):
            return self.anth_err(401, "未配置京东登录态：打开 /admin 填入 Cookie",
                                 "authentication_error")

        img_url, img_err = pick_image(req.get("messages") or [])
        if img_err:
            return self.anth_err(400, img_err)

        question = self.build_query(msgs, cfg)
        ok, resp, err = self._ask_jd(cfg, question, rid(20), img_url)
        if not ok:
            return self.anth_err(502, err, "upstream_error")

        mid = "msg_" + rid(22)
        model = req.get("model") or cfg.get("openai_model_name") or "jd-ai-doctor"
        want_stream = bool(req.get("stream"))

        if not want_stream:
            text = self.collect(resp)
            return self.out_json(200, {
                "id": mid, "type": "message", "role": "assistant", "model": model,
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": est_tokens(question),
                          "output_tokens": est_tokens(text)},
            })

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.cors()
        self.end_headers()
        self.close_connection = True

        def ev(name, obj):
            p = ("event: %s\ndata: %s\n\n"
                 % (name, json.dumps(obj, ensure_ascii=False))).encode("utf-8")
            self.wfile.write(b"%X\r\n" % len(p) + p + b"\r\n")
            self.wfile.flush()

        state = {"full": ""}
        out_chars = 0
        try:
            ev("message_start", {"type": "message_start", "message": {
                "id": mid, "type": "message", "role": "assistant", "model": model,
                "content": [], "stop_reason": None, "stop_sequence": None,
                "usage": {"input_tokens": est_tokens(question), "output_tokens": 0}}})
            ev("content_block_start", {"type": "content_block_start", "index": 0,
                                       "content_block": {"type": "text", "text": ""}})
            ev("ping", {"type": "ping"})
            for obj in self.iter_sse(resp):
                d = pick_delta(obj, state)
                if d:
                    out_chars += len(d)
                    ev("content_block_delta", {"type": "content_block_delta", "index": 0,
                                               "delta": {"type": "text_delta", "text": d}})
            ev("content_block_stop", {"type": "content_block_stop", "index": 0})
            ev("message_delta", {"type": "message_delta",
                                 "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                 "usage": {"output_tokens": max(1, out_chars // 2)}})
            ev("message_stop", {"type": "message_stop"})
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            try:
                resp.close()
            except Exception:
                pass


    def build_query(self, msgs, cfg):
        last_user = ""
        for m in reversed(msgs):
            if (m.get("role") or "") == "user":
                last_user = norm_content(m.get("content"))
                break
        if not cfg.get("merge_history") or len(msgs) <= 1:
            return last_user or "你好"

        lines = []
        for m in msgs:
            role = m.get("role") or "user"
            c = norm_content(m.get("content"))
            if role == "system":
                lines.append("设定：" + c)
            elif role == "assistant":
                lines.append("医生：" + c)
            else:
                lines.append("患者：" + c)
        return "以下是此前的对话记录，请据此继续回答最后一条：\n" + "\n".join(lines)

    def stream_id(self, req):
        sid = req.get("stream_chat_id") or req.get("user")
        if isinstance(sid, str) and 8 <= len(sid) <= 64:
            return sid
        return rid(32)

    def iter_sse(self, resp):
        """逐行读 SSE，产出解析后的 JSON 对象。"""
        buf = b""
        reader = getattr(resp, "read1", None) or resp.read
        while True:
            try:
                c = reader(CHUNK)
            except http.client.IncompleteRead as e:
                c = e.partial
            except Exception:
                break
            if not c:
                break
            buf += c
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line or not line.startswith(b"data:"):
                    continue
                payload = line[5:].strip()
                if payload == b"[DONE]":
                    return
                try:
                    yield json.loads(payload.decode("utf-8"))
                except Exception:
                    continue

    def collect(self, resp):
        state = {"full": ""}
        out = []
        for obj in self.iter_sse(resp):
            d = pick_delta(obj, state)
            if d:
                out.append(d)
        return "".join(out)


    def save_admin(self, cfg):
        try:
            p = json.loads(self.body().decode("utf-8") or "{}")
        except Exception:
            return self.out_json(400, {"error": {"message": "bad json"}})

        # 退出登录：清 Cookie + 会话 sid + 内存态
        if p.get("logout"):
            cfg["jd_cookie"] = ""
            cfg["screen_record_id"] = 0
            SESSION["sid"] = None
            save_config(cfg)
            self.log_message("logged out (cookie + sid cleared)")
            return self.out_json(200, {"ok": True, "logged_out": True,
                                       "config": cfg_public(cfg)})

        if p.get("jd_cookie"):
            cfg["jd_cookie"] = p["jd_cookie"].strip()
        if p.get("screen_item_id"):
            cfg["screen_item_id"] = int(p["screen_item_id"])
        if p.get("openai_model_name"):
            cfg["openai_model_name"] = p["openai_model_name"].strip()
        if "local_api_keys" in p and isinstance(p["local_api_keys"], list):
            cfg["local_api_keys"] = [str(x) for x in p["local_api_keys"] if str(x).strip()]
        if "merge_history" in p:
            cfg["merge_history"] = bool(p["merge_history"])
        save_config(cfg)
        self.out_json(200, {"ok": True, "config": cfg_public(cfg)})


def rid(n):
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(n))


ADMIN = r"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI 医生反代 · 配置</title><style>
:root{--bg:#0f1115;--p:#161a21;--line:#262b35;--fg:#e6e8ec;--dim:#8b93a1;--a:#10a37f}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",system-ui,sans-serif;padding:24px}
.wrap{max-width:760px;margin:0 auto}h1{font-size:18px;margin:0 0 4px}
.sub{color:var(--dim);font-size:12.5px;margin-bottom:20px}
.card{background:var(--p);border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:14px}
label{display:block;font-size:12.5px;color:var(--dim);margin:12px 0 5px}
textarea,input{width:100%;background:var(--bg);color:var(--fg);border:1px solid var(--line);
border-radius:8px;padding:9px 11px;font:13px/1.6 ui-monospace,Consolas,monospace;outline:none}
textarea{min-height:110px;resize:vertical}
input:focus,textarea:focus{border-color:var(--a)}
button{font:inherit;cursor:pointer;border-radius:8px;border:1px solid var(--line);
background:#1c2029;color:var(--fg);padding:8px 15px}
button.primary{background:var(--a);border-color:var(--a);color:#04211a;font-weight:650}
button.danger{background:#2a1618;border-color:#4a2529;color:#ff8f8f}
button.danger:hover{background:#3a1c1f;border-color:#6a3238;color:#ffb4b4}
.acct{display:flex;align-items:center;justify-content:space-between;gap:12px;
  background:#0f1319;border:1px solid var(--line);border-radius:9px;padding:10px 12px;margin-bottom:14px}
.acct .who{font-size:13px;color:var(--dim)}
.acct .who b{color:var(--a);font-weight:650}
.acct .who.off b{color:#ff8f8f}
.row{display:flex;gap:10px;align-items:center;margin-top:14px;flex-wrap:wrap}
.ok{color:var(--a)}.bad{color:#ff6b6b}
code{background:#0c0e12;padding:1px 5px;border-radius:4px;font-size:12px}
kbd{background:#0c0e12;border:1px solid var(--line);border-radius:4px;padding:1px 5px;font-size:12px}
a{color:#5eb0ef}
</style></head><body><div class="wrap">
<h1>AI 医生本地反代</h1>
<div class="sub">laputa.jd.com / AIRobotInquiryNew → 本地 + OpenAI 兼容</div>

<div class="card">
  <div class="acct">
    <span class="who" id="who">当前账号：<b>检测中…</b></span>
    <button class="danger" id="btn-logout" onclick="logout()">退出登录</button>
  </div>
  <label>京东登录 Cookie（必须，含 thor / pin）</label>
  <textarea id="cookie" placeholder="thor=...; pin=jd_xxx; light_key=...; "></textarea>
  <div class="sub" style="margin:8px 0 0">
    获取方式：浏览器打开 <a href="https://m.jd.com" target="_blank">m.jd.com</a> 登录 →
    <kbd>F12</kbd> → Network → 点任一请求 → 复制 Request Headers 里的整条 <code>Cookie</code> 粘进来。
  </div>
  <label>screenItemId</label>
  <input id="sid" value="174">
  <label>OpenAI 模型名（客户端填这个）</label>
  <input id="model" value="jd-ai-doctor">
  <label>本地 API Key（可选）</label>
  <input id="apikey" placeholder="留空 = 不校验，客户端 api_key 随便填">
  <div class="hint">填了之后，客户端必须带同样的 key；支持 Authorization: Bearer 和 x-api-key 两种头。</div>
  <div class="row">
    <label style="margin:0"><input type="checkbox" id="merge" checked style="width:auto">
      &nbsp;把多轮历史拼进单次请求</label>
  </div>
  <div class="row">
    <button class="primary" onclick="save()">保存</button>
    <button onclick="test()">测试连通</button>
    <span id="msg"></span>
  </div>
</div>

<div class="card">
  <label>接入 OpenAI 客户端</label>
  <pre style="margin:6px 0;color:var(--dim);font-size:12.5px">base_url = http://127.0.0.1:8899/v1
api_key  = 任意（除非配了 local_api_keys）
model    = jd-ai-doctor</pre>
  <label>直接用页面</label>
  <div class="sub" style="margin:0">
    <a href="/">http://127.0.0.1:8899/</a> —— 反代后的 AI 医生，登录态由上面 Cookie 注入。
  </div>
</div>
</div>
<script>
const $=i=>document.getElementById(i);

function setWho(c){
  const w=$('who');
  if(c && c.jd_cookie_set && c.jd_pin){
    w.className='who on';
    w.innerHTML='当前账号：<b>'+c.jd_pin+'</b>';
    $('btn-logout').disabled=false;
  } else if(c && c.jd_cookie_set){
    w.className='who on';
    w.innerHTML='当前账号：<b>已登录</b>';
    $('btn-logout').disabled=false;
  } else {
    w.className='who off';
    w.innerHTML='当前账号：<b>未登录</b>';
    $('btn-logout').disabled=true;
  }
}

async function logout(){
  if(!confirm('退出登录会清空京东 Cookie 和会话 sid。\n下次使用需要重新扫码。确定？')) return;
  const r=await fetch('/admin/config',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({logout:true})});
  const j=await r.json();
  if(r.ok){
    $('cookie').value='';
    $('cookie').placeholder='已退出，请粘贴新的 Cookie';
    setWho(j.config);
    $('msg').innerHTML='<span class="bad">已退出登录</span>';
    alert('已退出登录。\n\n重新扫码：双击「重新登录.bat」，或重新双击「一键启动.bat」。');
  } else {
    $('msg').innerHTML='<span class="bad">退出失败</span>';
  }
}

async function load(){
  const c=await (await fetch('/admin/config')).json();
  if(c.jd_cookie_set) $('cookie').placeholder='已保存 '+c.jd_cookie+'（留空=不修改）';
  $('sid').value=c.screen_item_id||174;
  $('model').value=c.openai_model_name||'jd-ai-doctor';
  $('merge').checked=!!c.merge_history;
  if((c.local_api_keys||[]).length){
    $('apikey').dataset.clear='1';
    $('apikey').placeholder='已设置（留空保存 = 清除）';
  }
  setWho(c);
}
async function save(){
  const b={screen_item_id:Number($('sid').value)||174,
           openai_model_name:$('model').value.trim(),
           merge_history:$('merge').checked};
  const cv=$('cookie').value.trim(); if(cv) b.jd_cookie=cv;
  const lk=$('apikey').value.trim();
  if(lk) b.local_api_keys=[lk];
  else if($('apikey').dataset.clear==='1') b.local_api_keys=[];
  const r=await fetch('/admin/config',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(b)});
  const j=await r.json();
  $('msg').innerHTML = r.ok ? '<span class="ok">已保存'+(lk?'（已开启鉴权）':'')+'</span>'
    : '<span class="bad">失败 '+(j.error&&j.error.message)+'</span>';
  if(r.ok){ $('apikey').dataset.clear=''; setWho(j.config); }
}
async function test(){
  $('msg').textContent='请求中…';
  const t0=performance.now();
  try{
    const r=await fetch('/v1/chat/completions',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({model:'jd-ai-doctor',stream:false,
        messages:[{role:'user',content:'你好'}]})});
    const txt=await r.text();
    const dt=((performance.now()-t0)/1000).toFixed(1);
    $('msg').innerHTML = r.ok
      ? '<span class="ok">成功 '+dt+'s</span>'
      : '<span class="bad">HTTP '+r.status+'</span> '+txt.slice(0,300);
  }catch(e){ $('msg').innerHTML='<span class="bad">'+e+'</span>' }
}
load();
</script></body></html>"""


def main():
    cfg = load_config()
    host, port = cfg.get("host") or "127.0.0.1", int(cfg.get("port") or 8899)
    a = sys.argv[1:]
    for i, x in enumerate(a):
        if x == "--port" and i + 1 < len(a):
            port = int(a[i + 1])
        if x == "--host" and i + 1 < len(a):
            host = a[i + 1]

    srv = ThreadingHTTPServer((host, port), H)
    srv.daemon_threads = True

    ok = bool(cfg.get("jd_cookie"))
    print("=" * 64)
    print(" 京东 AI 医生 · 本地反代")
    print(" 页面     http://%s:%d/" % (host, port))
    print(" 配置     http://%s:%d/admin" % (host, port))
    print(" OpenAI   http://%s:%d/v1   model=%s" % (host, port, cfg.get("openai_model_name")))
    print(" 登录态   %s" % ("已配置" if ok else "缺失 → 打开 /admin 填 Cookie"))
    print(" 配置文   %s" % CONFIG_PATH)
    print("=" * 64)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
