#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
京东登录态自动获取器（零依赖）

原理
  本机 Chrome 159 的 Cookie 是 v20（App-Bound Encryption）加密，DPAPI 解不开，
  而且 pip 装不了第三方库。所以不碰数据库，改走 CDP：
  启动一个专用 profile 的 Chrome，开 DevTools 端口，用 WebSocket 直接向浏览器
  要明文 Cookie（Storage.getCookies），顺手绕过 v20 加密。

流程
  1) 用固定 profile 启动浏览器（有头，扫码要用）
  2) 读 Cookie，找 thor + pin（兼容旧版 pt_key + pt_pin）
  3) 找到 → 打一次 chatbot-api 验证 pin 能不能解出来
       有效 → 写入 config.json，退出
       无效 → 当作没登录，进第 4 步
  4) 打开京东登录页，轮询等扫码（默认 300 秒）
  5) 拿到 → 验证 → 写入 config.json
  6) 关浏览器

  profile 是固定的，登录一次之后下次直接复用，不再扫码。

用法
  python autologin.py                 # 自动：有就复用，没有就引导扫码
  python autologin.py --force         # 强制重新登录
  python autologin.py --wait 600      # 等扫码时间
  python autologin.py --no-verify     # 跳过有效性校验
  python autologin.py --headless      # 无头（仅调试，扫不了码）
"""

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("JD_PROXY_CONFIG") or os.path.join(BASE_DIR, "config.json")
def _data_dir():
    if sys.platform.startswith("win"):
        return os.environ.get("LOCALAPPDATA") or BASE_DIR
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support")
    return os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")


PROFILE_DIR = os.path.join(_data_dir(), "jd-doctor-profile")
CDP_PORT = 9411
LOGIN_URL = "https://passport.jd.com/new/login.aspx"
SSE_URL = "https://chatbot-api.jd.com/sse/api/stream"

CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.join(os.environ.get("LOCALAPPDATA", ""),
                 r"Google\Chrome\Application\chrome.exe"),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/snap/bin/chromium",
    "/usr/bin/microsoft-edge",
    "/usr/bin/brave-browser",
]


def find_browser():
    for p in CANDIDATES:
        if p and os.path.isfile(p):
            return p
    return None


def log(msg):
    print(msg, flush=True)


class WS:
    """够用就好的 WebSocket 客户端：只处理 CDP 的单帧文本消息。"""

    def __init__(self, url, timeout=30):
        u = urlsplit(url)
        host, port = u.hostname, u.port or 80
        path = u.path + ("?" + u.query if u.query else "")
        self.s = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n" % (path, host, port, key))
        self.s.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            d = self.s.recv(4096)
            if not d:
                raise RuntimeError("握手失败：连接被关闭")
            buf += d
        head, _, rest = buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError("握手失败: " + head.decode("latin1")[:160])
        self.buf = rest

    def _read(self, n):
        while len(self.buf) < n:
            d = self.s.recv(65536)
            if not d:
                raise ConnectionError("连接关闭")
            self.buf += d
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, data, opcode=1):
        mask = os.urandom(4)
        n = len(data)
        hdr = bytes([0x80 | opcode])
        if n < 126:
            hdr += bytes([0x80 | n])
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.s.sendall(hdr + mask + masked)

    def _recv(self):
        h = self._read(2)
        op = h[0] & 0x0F
        n = h[1] & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._read(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._read(8))[0]
        mask = self._read(4) if (h[1] & 0x80) else None
        payload = self._read(n) if n else b""
        if mask:
            payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        if op == 8:
            raise ConnectionError("对端关闭")
        if op == 9:
            self._send(payload, opcode=0xA)
            return self._recv()
        return payload

    def call(self, mid, method, params=None):
        self._send(json.dumps({"id": mid, "method": method,
                               "params": params or {}}).encode())
        while True:
            m = json.loads(self._recv())
            if m.get("id") == mid:
                return m

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


def cdp_ready(port=CDP_PORT, timeout=0.8):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port,
                                    timeout=timeout) as r:
            return json.loads(r.read())
    except Exception:
        return None


def launch(browser, headless=False):
    os.makedirs(PROFILE_DIR, exist_ok=True)
    args = [browser, "--remote-debugging-port=%d" % CDP_PORT,
            "--user-data-dir=" + PROFILE_DIR,
            "--no-first-run", "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
            "--window-size=480,900"]
    if headless:
        args += ["--headless=new", "--disable-gpu"]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        args.append("--no-sandbox")
    args.append(LOGIN_URL)
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_cdp(timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = cdp_ready()
        if v:
            return v
        time.sleep(0.3)
    return None


def get_cookies(ws, mid):
    r = ws.call(mid, "Storage.getCookies")
    return r.get("result", {}).get("cookies", []) or []


def jd_cookie_string(cookies):
    """挑出京东相关的 cookie，拼成上游能直接用的 Cookie 头。"""
    keep = []
    seen = set()
    for c in cookies:
        dom = (c.get("domain") or "").lower()
        name = c.get("name") or ""
        val = c.get("value") or ""
        if not name or not val:
            continue
        if not ("jd.com" in dom or "healthjd.com" in dom or "360buyimg.com" in dom):
            continue
        if name.startswith("__") and name not in ("__jda", "__jdb", "__jdc", "__jdv"):
            # 保留主要埋点键，其余 __ 开头的一般无用
            pass
        if name in seen:
            continue
        seen.add(name)
        keep.append("%s=%s" % (name, val))
    return "; ".join(keep)


def has_login(cookies):
    """识别登录态。新旧两套体系都认：
       旧：pt_key + pt_pin
       新（当前京东）：thor + pin（+ light_key）
    """
    pin = old_key = thor = None
    for c in cookies:
        n = (c.get("name") or "").lower()
        v = c.get("value") or ""
        dom = (c.get("domain") or "").lower()
        if not v:
            continue
        if n == "pt_pin":
            pin = pin or v
        elif n == "pt_key" and v.lower() != "deleted":
            old_key = old_key or v
        elif n == "thor":
            thor = thor or v
        elif n == "pin" and "jd.com" in dom:
            pin = pin or v
    if (thor and pin) or (old_key and pin):
        return True, pin, (old_key or thor)
    return False, pin, (old_key or thor)


def verify(cookie_str):
    """打一次真实接口，确认 pin 能被解出来。返回 (ok, 说明)"""
    body = json.dumps({
        "query": {"content": "你好", "customJsonData": "{}"},
        "streamChatId": "verify%d" % int(time.time()),
        "channel": "", "screenRecordId": -1,
        "screenItemId": 174, "userUa": "ios",
    }, ensure_ascii=False).encode()
    req = urllib.request.Request(SSE_URL, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "sourceType": "h5",
        "x-requested-with": "XMLHttpRequest",
        "Origin": "https://laputa.jd.com",
        "Referer": "https://laputa.jd.com/",
        "Cookie": cookie_str,
        "Accept-Encoding": "identity",
    })
    import ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        r = urllib.request.urlopen(req, timeout=25, context=ctx)
        head = r.read(400).decode("utf-8", "replace")
        r.close()
    except urllib.error.HTTPError as e:
        head = e.read(400).decode("utf-8", "replace")
    except Exception as e:
        return False, "网络异常: %s" % e

    if "0005" in head or "pin不能为空" in head:
        return False, "网关没解出 pin（登录态无效或已过期）"
    if '"code":"0' in head or "data:" in head or "text" in head:
        return True, "接口已接受登录态"
    return True, "返回: " + head[:100]


def save_cookie(cookie_str):
    cfg = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
    cfg["jd_cookie"] = cookie_str
    cfg.setdefault("host", "127.0.0.1")
    cfg.setdefault("port", 8899)
    cfg.setdefault("screen_item_id", 174)
    cfg.setdefault("openai_model_name", "jd-ai-doctor")
    cfg.setdefault("merge_history", True)
    cfg.setdefault("local_api_keys", [])
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


def main():
    args = sys.argv[1:]
    force = "--force" in args
    no_verify = "--no-verify" in args
    headless = "--headless" in args
    keep_open = "--keep-open" in args
    wait_sec = 300
    if "--wait" in args:
        try:
            wait_sec = int(args[args.index("--wait") + 1])
        except Exception:
            pass

    browser = find_browser()
    if not browser:
        log("[x] 找不到 Chrome / Edge，无法自动获取。请到 /admin 手动粘贴 Cookie。")
        return 1
    log("[1/4] 浏览器: %s" % os.path.basename(browser))

    v = cdp_ready()
    launched = False
    if v:
        log("[2/4] 复用已在运行的反代浏览器")
    else:
        log("[2/4] 启动专用浏览器（profile: %s）" % PROFILE_DIR)
        launch(browser, headless)
        launched = True
        v = wait_cdp(30)
        if not v:
            log("[x] DevTools 端口没起来。可能该 profile 已被别的浏览器窗口占用，")
            log("    请关掉那个窗口再重试。")
            return 1

    def finish(ws, code):
        """收尾：自己拉起的浏览器顺手关掉（cookie 已留在 profile 里）。"""
        if launched and not keep_open:
            try:
                ws.call(9999, "Browser.close")
            except Exception:
                pass
        ws.close()
        return code

    ws = WS(v["webSocketDebuggerUrl"])
    mid = 1
    ok, pin, key = False, None, None
    tried = set()          # 已校验失败过的 cookie 指纹，避免反复打接口

    def sig(p, k):
        return "%s|%s" % (p or "", (k or "")[:20])

    if not force:
        mid += 1
        cookies = get_cookies(ws, mid)
        ok, pin, key = has_login(cookies)
        if ok:
            log("[3/4] 发现已保存登录态: %s" % pin)
            cs = jd_cookie_string(cookies)
            if no_verify:
                ok = True
            else:
                ok, why = verify(cs)
                log("      校验: %s" % why)
            if ok:
                save_cookie(cs)
                log("[ok] 登录态有效，已写入 config.json（%d 字符）" % len(cs))
                return finish(ws, 0)
            tried.add(sig(pin, key))
            log("      登录态失效，转手动扫码")
        else:
            log("[3/4] 没有已保存的登录态")

    log("[4/4] 请在打开的浏览器里扫码登录京东（最多等 %d 秒）" % wait_sec)
    log("     登录完成后无需操作，脚本会自动检测")
    t0 = time.time()
    last_print = 0
    dead = 0
    while time.time() - t0 < wait_sec:
        mid += 1
        try:
            cookies = get_cookies(ws, mid)
            dead = 0
        except Exception:
            cookies = []
            dead += 1
            if dead >= 3:
                log("[x] 浏览器已关闭，停止等待。")
                return 1
        ok, pin, key = has_login(cookies)
        el = int(time.time() - t0)
        s = sig(pin, key)
        if ok and s not in tried:
            tried.add(s)
            cs = jd_cookie_string(cookies)
            log("      检测到 pt_pin=%s，长度 %d，校验中…" % (pin, len(cs)))
            if no_verify:
                save_cookie(cs)
                log("[ok] 已写入 config.json")
                return finish(ws, 0)
            good, why = verify(cs)
            log("      校验: %s" % why)
            if good:
                save_cookie(cs)
                log("[ok] 登录成功，已写入 config.json")
                return finish(ws, 0)
            log("      该登录态无效，继续等待新的扫码")
        if el - last_print >= 10:
            last_print = el
            log("      等待中… %ds" % el)
        time.sleep(1.2)

    log("[x] 超时未检测到登录。可重跑，或到 /admin 手动粘贴 Cookie。")
    return finish(ws, 2)


if __name__ == "__main__":
    sys.exit(main())
