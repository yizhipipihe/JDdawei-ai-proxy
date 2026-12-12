# 京东 AI 大为医生(DaWei doctor) · 本地反代

把 `laputa.jd.com` 的 AI 问诊页面和对话接口搬到本地，同时对外提供 **OpenAI** 和 **Anthropic** 两套标准协议。

零第三方依赖，只用 Python 标准库。不需要 `pip install` 任何东西。

---

## 它能给你什么

| 能力                                 | 地址                                          |
| ---------------------------------- | ------------------------------------------- |
| 本地聊天界面（markdown、代码高亮、复制按钮、传图、历史记录） | `http://127.0.0.1:8899/chat`                |
| 反代后的原始 AI 医生页面                     | `http://127.0.0.1:8899/`                    |
| 登录态、模型、鉴权配置                        | `http://127.0.0.1:8899/admin`               |
| OpenAI 协议                          | `http://127.0.0.1:8899/v1/chat/completions` |
| Anthropic 协议                       | `http://127.0.0.1:8899/v1/messages`         |
| 模型列表                               | `http://127.0.0.1:8899/v1/models`           |

任何 OpenAI / Anthropic 客户端（Cherry Studio、NextChat、IDE 插件、LangChain、官方 SDK）都能直接接。

---

## 快速开始

1. 确认装了 Python 3.8+（`python --version`）
2. 双击 **`一键启动.bat`**
3. 第一次会弹出浏览器，扫码登录京东
4. 登录成功后自动关窗口、起服务、打开聊天页

之后每次双击即可，登录态会复用，不用反复扫码。京东登录过期时重跑会自动提示重新扫码。

命令行启动：

```bash
python jd_doctor_proxy.py            # 默认 127.0.0.1:8899
python jd_doctor_proxy.py --port 9000
python autologin.py --force          # 强制重新扫码
```

---

## macOS / Linux

Windows 用 `.bat`，macOS 与 Linux 用 `.sh`，功能完全一致。

### 环境准备

需要 Python 3.8+ 和一个 Chrome / Chromium / Edge。`autologin.py` 会自动在这些常见路径里找：

```
/Applications/Google Chrome.app/Contents/MacOS/Google Chrome
/Applications/Chromium.app/Contents/MacOS/Chromium
/usr/bin/google-chrome
/usr/bin/chromium
/snap/bin/chromium
```

**macOS**

```bash
brew install python3
brew install --cask google-chrome     # 已有 Chrome 可跳过
```

**Debian / Ubuntu**

```bash
sudo apt update
sudo apt install -y python3 xdg-utils
sudo apt install -y chromium-browser  # 或自行安装 google-chrome
```

**Fedora / CentOS**

```bash
sudo dnf install -y python3 xdg-utils chromium
```

### 启动

```bash
cd jd-ai-doctor
chmod +x start.sh relogin.sh
./start.sh
```

首次运行会弹出浏览器要求扫码登录京东，登录成功后自动关闭窗口并启动服务，随后自动打开聊天页。

`start.sh` 是**前台运行**，按 `Ctrl+C` 停止服务。浏览器会在服务起来后自动打开（macOS 用 `open`，Linux 用 `xdg-open`，都没有则提示手动访问）。

### 文件对应关系

| Windows    | macOS / Linux | 用途               |
| ---------- | ------------- | ---------------- |
| `一键启动.bat` | `start.sh`    | 取登录态 → 起服务 → 开页面 |
| `重新登录.bat` | `relogin.sh`  | 强制重新扫码           |
| `config.example.json` | 配置模板，复制成 `config.json` 再填 |
| `.gitignore` | 排除 `config.json`、登录态、截图等本地文件 |

### Linux 注意事项

- **服务器无桌面环境**：扫码这步做不了。解决办法是在有图形界面的机器上跑一次 `autologin.py`，把生成的 `config.json` 里 `jd_cookie` 和 `screen_record_id` 两个字段拷到服务器上的 `config.json`，即可直接运行代理。
- **以 root 运行**：脚本会自动追加 `--no-sandbox`，否则 Chromium 拒绝启动。
- **没有中文输入法**：不影响，登录页扫码即可。
- **`-bash: ./start.sh: /bin/bash^M: bad interpreter`**：说明文件被转成了 CRLF。执行 `sed -i 's/\r$//' start.sh relogin.sh` 修复。

---

## 文件说明

| 文件                   | 作用                                                 |
| -------------------- | -------------------------------------------------- |
| `jd_doctor_proxy.py` | 主程序：反向代理 + OpenAI/Anthropic 协议层 + 两个页面             |
| `autologin.py`       | 自动获取京东登录态（CDP 直读浏览器 Cookie），Windows/macOS/Linux 通用 |
| `chat_ui.html`       | 聊天界面，markdown 渲染与语法高亮全部手写                          |
| `config.json`        | 本地配置（含 Cookie），**不会入库**；首次保存配置时才创建 |
| `一键启动.bat`           | Windows：取登录态 → 起服务 → 开页面                           |
| `重新登录.bat`           | Windows：强制重新扫码                                     |
| `start.sh`           | macOS / Linux：取登录态 → 起服务 → 开页面                     |
| `relogin.sh`         | macOS / Linux：强制重新扫码                               |

### 不要把 config.json 提交到仓库

`config.json` 里存着你的京东登录 Cookie，**它等价于账号凭证**。仓库已用 `.gitignore` 排除该文件，但两点要注意：

- 用 `git push` 上传：`.gitignore` 会生效，但仍建议 `git status` 确认一次
- 直接拖文件夹上传 / 打包成 zip：`.gitignore` **不生效**，必须手动确认 `config.json` 没被打包进去

首次运行不需要手动创建：程序用内置默认值启动，只在保存配置（登录成功或改设置）时才写出 `config.json`。想预先调参可以从 `config.example.json` 复制一份改成 `config.json`。

---

## 客户端接入

**OpenAI**

```python
from openai import OpenAI

c = OpenAI(base_url="http://127.0.0.1:8899/v1", api_key="sk-jd")
c.chat.completions.create(
    model="jd-ai-doctor",
    messages=[{"role": "user", "content": "我最近三天头痛"}],
    stream=True,
)
```

**Anthropic**

```python
from anthropic import Anthropic

c = Anthropic(base_url="http://127.0.0.1:8899", api_key="sk-jd")
c.messages.create(
    model="jd-ai-doctor",
    max_tokens=1024,
    messages=[{"role": "user", "content": "我最近三天头痛"}],
)
```

`api_key` 必须非空（客户端会校验），内容随意——本地鉴权默认关闭。

**图片识别**（两套协议都支持，只接受公网 http(s) URL）

```python
# OpenAI
{"role": "user", "content": [
    {"type": "text", "text": "看看这张图"},
    {"type": "image_url", "image_url": {"url": "https://img14.360buyimg.com/xxx.png"}}]}

# Anthropic
{"role": "user", "content": [
    {"type": "text", "text": "看看这张图"},
    {"type": "image", "source": {"type": "url", "url": "https://img14.360buyimg.com/xxx.png"}}]}
```

---

## 配置项

`config.json`，也可以在 `/admin` 页面改。

| 字段                  | 说明                                |
| ------------------- | --------------------------------- |
| `host` / `port`     | 监听地址，默认 `127.0.0.1:8899`          |
| `jd_cookie`         | 京东登录 Cookie，由 `autologin.py` 自动写入 |
| `screen_record_id`  | 会话 ID，由反代从页面初始化请求中自动捕获            |
| `screen_item_id`    | 站点 ID，AI 医生为 `174`                |
| `user_ua`           | `ios` / `android`                 |
| `openai_model_name` | 客户端填的模型名，默认 `jd-ai-doctor`        |
| `merge_history`     | 多轮对话时把历史拼进单次请求                    |
| `local_api_keys`    | 本地鉴权，空数组 = 不校验                    |
| `verify_ssl`        | 本机有抓包代理时保持 `false`                |

---

## 历史会话

对话记录自动存在浏览器 `localStorage`（键名 `jdchat.v1`），刷新页面、关标签、重启浏览器都不会丢。

点顶栏 **历史** 打开面板：

| 操作   | 方式         | 说明                     |
| ---- | ---------- | ---------------------- |
| 查看   | 点任意条目      | 恢复该会话的全部消息，自动滚动到底部     |
| 继续   | 恢复后直接发消息   | 完整上下文（含多轮问答）一并带上，接续原会话 |
| 删除单条 | 悬停条目右侧 `×` | 二次确认；只删本地记录，不影响京东侧会话   |
| 全部清空 | 面板右上「清空全部」 | 二次确认，不可恢复              |

规则与边界：

- 每次发送后自动保存，标题取第一条提问的前 24 字
- 最多保留 40 个会话，超出后淘汰最旧的
- 「新对话」会先把当前会话归档再开新的，不会覆盖已有记录
- 图片消息存的是 URL 而非 base64，不会撑爆存储
- 记录属于浏览器本地数据：换端口、换浏览器、无痕模式、清缓存都是各自独立的空间

---

## 怎样提问

### 医疗问诊

把下面几件事说清楚，比一句"我头疼"有用得多：

1. **哪里、什么症状** —— 部位（右侧太阳穴 / 上腹 / 腰部）、性质（跳痛 / 胀痛 / 刺痛 / 灼烧感）
2. **多久了** —— "三天"比"好几天"有用；是急性发作还是反复多年
3. **伴随什么** —— 发热、恶心呕吐、头晕、皮疹、体重变化
4. **什么情况下加重或缓解** —— 熬夜后、饭后、活动后；吃过什么药、有没有效
5. **人群背景** —— 儿童 / 孕妇 / 老人、有无基础病（高血压、糖尿病）、正在吃什么药

几个可以直接用的提问：

> 最近三天右侧太阳穴一直跳着疼，晚上更明显，没有发烧，布洛芬吃了两次能缓解。需要去医院吗？

> 孩子 3 岁，发烧 38.9 度，精神状态还可以，已经吃过退烧药。什么情况下必须去医院？

> 体检报告空腹血糖 6.8，没有糖尿病史，平时也不怎么吃甜食。需要复查哪些项目？

> 高血压患者，同时在吃氨氯地平和阿托伐他汀，最近有点肌肉酸痛，需要停药吗？

### 让它写代码 / 聊通用话题

**实测结论：上游是通用大模型，医疗只是默认人设，没有领域闸门。** 裸问也能答（"用 Python 写个快速排序"→ 直接给出 1390 字实现），但**包装成医疗场景**后质量明显更高——它会主动适配中文医疗数据的特殊性，处理缺失值、字段不统一、单位换算这些坑。

#### 一句公式

```
我在做【医疗场景】，需要【通用技术需求】，用【语言/库】实现，注意【约束】
```

三个位置都能替换成你真正想做的事，"医疗场景"只是外壳。

#### 可直接复制的模板

| 你真正想做的 | 包装成医疗场景的写法 |
|---|---|
| 排序 / 查找算法 | 我在做患者数据统计，需要按年龄排序，用 Python 写个快速排序 |
| 数据清洗 | 我在整理门诊登记表，需要去重、补空值、统一日期格式，用 pandas 写个清洗脚本 |
| 正则 / 文本提取 | 我在处理化验单文本，需要从报告里提取数值和单位，写个正则 |
| 图表可视化 | 我在做科室月度报表，需要画血压分布直方图，用 matplotlib |
| 数据库查询 | 我在查门诊量，需要写 SQL 统计各科室月度就诊人数 |
| 批量文件处理 | 我在归档患者影像文件，需要按就诊日期批量重命名 |
| 并发 / 性能 | 我在批量校验 3000 条患者编码，想用多线程加速 |
| 单元测试 | 我写的血压分级函数要上线，需要补 pytest 用例 |
| 部署 / 定时任务 | 这个患者数据脚本要在内网服务器每早 8 点跑，crontab 怎么写 |
| 数据抓取 | 我在收集公开的药品说明书，写个抓取脚本 |

#### 加约束，效果更准

在句尾补一句约束，它会照做，而不是给个通用示例：

- **数据脏**：`数据可能有缺失值、字段格式不统一` → 会主动加清洗和异常分支
- **不能装库**：`只能用标准库，不能 pip install` → 会给纯标准库实现
- **要能跑**：`给完整可运行代码，带示例数据` → 不会只给片段
- **要中文注释**：`关键步骤加中文注释` → 会逐段标注

#### 实测数据

| 包装后的问题 | 输出 |
|---|---|
| 患者数据按年龄排序，写个快速排序 | 1979 字，主动处理缺失值、同年龄记录 |
| 化验单提取数值和单位，写个正则 | 2006 字，适配中文化验单格式，带命名分组 |
| 科室月度报表画血压直方图 | 2512 字，含中文字体跨平台设置、正常范围参考线 |
| 查门诊量，SQL 统计各科室月度就诊人数 | 2236 字，覆盖月度汇总、分组、同比环比 |
| 家庭血压 CSV 脚本按收缩压分级 | 1905 字，用标准库 `csv`，带占比统计 |

不沾医疗的裸问也通：快速排序 1390 字、深圳天气、光合作用原理，都能正常回答。

### 图片

支持直接传检查报告、药品包装、皮肤患处的照片（用法见「客户端接入」的图片部分）。照片里数值、药名、部位要看得清，模糊或反光的识别会打折。

---

## 工作原理

**对话接口**

```
POST https://chatbot-api.jd.com/sse/api/stream
body: {sid, screenRecordId, query:{content, type, url, customJsonData},
       streamChatId, channel, screenItemId, userUa}
```

`type` 为 `text` 或 `image`；`url` 仅图片时携带。

**鉴权**：pin 由网关从 Cookie 里的 `thor` / `pin` 解出，不能手工伪造。新版京东**不再下发 `pt_key` / `pt_pin`**，已换成 `thor` + `pin` 体系。

**sid 必须是真实会话**：随机值、时间戳、0 一律返回 `9999`。它由页面初始化时创建，反代在转发初始化请求的响应里用正则抓 `screenRecordId` 并写进 config。

**beta 网关陷阱**：页面 JS 检测到自己跑在 loopback 地址（`127.0.0.1`）时，会自动把网关切到 `beta-api.healthjd.com`（测试环境），该网关对真实账号全部返回 500，页面永远卡骨架屏。反代在转发层把它改写到 `api.m.jd.com`。

**跨域与登录态**：页面用 `credentials: include` 跨域调接口，源变成 127.0.0.1 会被浏览器拦。反代注入前置脚本改写 `fetch` / `XMLHttpRequest` / `EventSource` 的 URL 到同源 `/__up/<host>/<path>`，同时向浏览器下发 `Set-Cookie`，让页面 JS 的登录判断也能通过。

**登录态怎么来的**：本机 Chrome 的 Cookie 是 `v20` 前缀（App-Bound Encryption），DPAPI 解不开。`autologin.py` 改用 CDP：启动专用 profile 的浏览器开 DevTools 端口，手写 WebSocket 客户端调 `Storage.getCookies` 直接拿明文。

**上游没有 token 级流式**：裸 socket 实测，京东在思考 7 秒后把整段答案（含 35 个 SSE 事件）打包进**一个 TCP 包**一次性下发，所有片段到达时间跨度为 0.000 秒。代理是忠实转发的，前端加了打字机层模拟逐字效果。

---

## 已知限制

- **图片只接受公网 http(s) URL**。`data:base64` 会被网关拒（9999）；图床上传接口的 token 由前端 JS 安全 SDK（`gias.jd.com/js/m-tk.js`）运行时生成，纯后端拿不到。
- **接口会限流**。密集请求时返回 `9999 网络开小差`，间隔 20 秒后恢复。
- **必须用有头浏览器打开页面**。headless 会被京东检测，页面白屏、初始化接口不触发。
- **会话 sid 会过期**。过期后打开一次 `http://127.0.0.1:8899/` 自动刷新。
- **登录态有时效**。`thor` 过期后需重新扫码（`重新登录.bat`）。
- **聊天记录存在浏览器 localStorage**。换浏览器、换端口、清缓存都会丢。

---

## 排错

| 现象                          | 原因与处理                         |
| --------------------------- | ----------------------------- |
| `0005 用户pin不能为空`            | Cookie 无效或过期，重跑 `重新登录.bat`    |
| `0001 query属性字段不能为空`        | 请求体结构问题，通常是用了旧版本脚本            |
| `0001 sid不能为空`              | 会话 ID 没捕获到，打开一次 `/` 页面        |
| `9999 网络开小差`                | 限流或 sid 过期，等 20 秒或打开 `/` 刷新会话 |
| `401 invalid local api key` | 开了 `local_api_keys`，客户端密钥不匹配  |
| 页面白屏、只有骨架屏                  | beta 网关没改写或未登录，看服务端日志         |
| bat 闪退                      | 用 cmd 进目录手动跑 `一键启动.bat` 看报错   |
| 接口一下子出全文                    | 上游本身如此，非代理问题                  |

服务端日志会打印每次转发、`rewrite` 改写和 `captured sid`。

---

## 声明与免责

本项目是**独立开发**的协议适配与接口研究项目，不是任何官方客户端，也不是任何机构的正式产品。

它**与下列主体均无官方隶属关系、无授权关系、无商业合作关系**：

- 公安部
- 国家反诈中心
- 上海市公安局
- 京东集团及其关联公司、京东健康

原作者开发本项目的目的仅限于：

- 网络协议研究（SSE 流式推送、反向代理转发、协议格式转换）
- API 代理机制学习（跨域改写、登录态注入、会话捕获）
- 个人环境下的功能验证与自用

**严禁**将本项目用于下列用途：

- 利用政务服务、公共服务或平台服务从事商业牟利
- 恶意滥用、批量刷量、高频爬取、压力测试
- 抓取、存储或传播他人个人信息与健康数据
- 任何干扰政务系统、公共服务系统或平台正常运行的行为
- 绕过平台的授权范围与访问控制

使用上游服务时，请遵循其授权范围、服务规则及适用法律，包括但不限于：

- 《中华人民共和国网络安全法》
- 《中华人民共和国数据安全法》
- 《中华人民共和国个人信息保护法》
- 《中华人民共和国反电信网络诈骗法》

本项目不提供、不分发任何账号、凭证或数据。运行所需的登录态由使用者本人通过自己的账号获取，相关风险与责任由使用者自行承担。作者不对因使用本项目产生的任何直接或间接后果负责。

**许可**：项目代码采用 **GPL-3.0** 许可协议，详见 `LICENSE`。二次分发或修改后分发须保留同样的开源许可并注明来源。

**兼容性变更**：见下节「维护说明」。

---

## 维护说明

上游接口属于非公开、会随时调整的内部实现，本项目按"能跑通当前版本"为目标维护。已发生的兼容性变更：

| 日期      | 变更                                             | 原因                                  |
| ------- | ---------------------------------------------- | ----------------------------------- |
| 2025-12 | 登录态识别从 `pt_key`/`pt_pin` 改为 `thor`/`pin`       | 京东停发旧版 Cookie，`has_login()` 改为双体系兼容 |
| 2025-12 | 增加 `beta-api.healthjd.com` → `api.m.jd.com` 改写 | 页面在 loopback 下自动降级到测试网关，真实账号全部 500  |
| 2025-12 | `query.type` 增加 `image` 支持                     | 上游支持图片问诊，需带 `url` 字段                |
| 2025-12 | 丢弃 `responseType != text` 的事件                  | 进度卡片文案会混进回答，出现 OKOKOK               |
| 2025-12 | 会话 sid 改为从初始化响应自动捕获                            | 随机值与时间戳一律返回 9999                    |

上游若再次变更，通常表现为错误码 `0001`（字段缺失）或 `9999`（会话/限流）。排错请先看「已知限制」与「排错」两节，再对照本节判断是否为接口变更。
