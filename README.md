# surething-2api

把 [SureThing](https://surething.io) 的 Agent 对话包装成本地 OpenAI 兼容端点。

SureThing 本身不提供公开的模型 API，它是一个 task/Agent 平台。本项目的做法是复用浏览器登录态，把它的对话接口转成标准的 `/v1/chat/completions`。

## 架构

```
OpenAI 客户端
    │  POST /v1/chat/completions
    ▼
本地 FastAPI (127.0.0.1:8000)
    │  ① PATCH /api/projects/{id}         切换 model_tier
    │  ② POST /api/assistant/stream-v2    投递消息，返回 202
    │  ③ 订阅 Centrifugo WebSocket        接收流式事件
    ▼
surething.io
    │  ui-message-stream: text-start / text-delta / text-end
    │  turn.completed
    ▼
转成 data: {...} SSE chunk，回给客户端
```

关键点：SureThing 的回复**不走 HTTP 响应体**，而是通过 `wss://ws.surething.io` 的 Centrifugo 频道推送。桥接层必须同时维护 HTTP 和 WebSocket 两条链路。

## 依赖

- Python 3.10+
- 已登录的 SureThing 账号（免费档即可，Ultra 档需要付费订阅）
- CloakBrowser（用于首次登录抓取 cookie，之后不再需要）

```bash
pip install -r requirements.txt
```

## 配置

### 1. CloakBrowser 内核

项目依赖 CloakBrowser 的 stealth Chromium。它默认带 license 校验，本项目用「替换验签公钥 + 本地签发令牌」的方式绕过。

```bash
# 生成密钥对，同时把公钥打进 chrome.dll
python setup_keys.py --patch "D:\cloakcore\chromium-158.0.8127.36-pro\chrome.dll"
```

打补丁后，原文件会备份为 `chrome.dll.orig`。

### 2. 启动本地授权服务

```bash
python license_server.py
```

监听 `127.0.0.1:8010`，用 `priv.pem` 签发 `scale` 档令牌。**需要常驻**，关掉浏览器就起不来了。

`start_license.bat` 是 Windows 下的一键启动脚本。

### 3. 登录并保存 cookie

```bash
python login_cookie.py
```

会弹出浏览器，你手动登录。脚本通过 CDP 读取 HttpOnly cookie（普通方式读不到），保存到 `state.json`，并自动发现默认项目的 `project_id` 和 `conversation_id`。

`state.json` 含敏感凭证，已被 `.gitignore` 排除。

### 4. 启动桥接服务

```bash
python surething_openai.py
```

```
Base URL : http://127.0.0.1:8000/v1
API Key  : 任意值（服务端不校验）
```

## 使用

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8000/v1",
    api_key="any",
)

r = client.chat.completions.create(
    model="surething-smart",
    messages=[{"role": "user", "content": "你好"}],
)
print(r.choices[0].message.content)
```

流式：

```python
stream = client.chat.completions.create(
    model="surething-smart",
    messages=[{"role": "user", "content": "数到三"}],
    stream=True,
)
for chunk in stream:
    if chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="")
```

## 模型档位

SureThing 有四档，对应它的 `model_tier` 设置：

| model | 底层模型 | credits 倍率 | 备注 |
|---|---|---|---|
| `surething-ultra` | Fable 5.2 | 2× | 需付费订阅，免费账号返回 402 |
| `surething-smart` | Opus 5.5 | 1× | 默认档 |
| `surething-standard` | Sonnet 5.5 | 0.5× | |
| `surething-lite` | GPT-6 Luna | 0.05× | 最省 |

传对应的 model 名，桥接层会先 PATCH 项目设置切换档位，再发消息。

**切档是全局的**：改动的是项目级设置，网页端的选择器会同步变化。并发请求不同档位会互相覆盖。

## 文件说明

```
surething_openai.py   桥接服务主体（FastAPI + httpx + websockets）
login_cookie.py       首次登录，抓取 HttpOnly cookie
license_server.py     CloakBrowser 本地授权服务
setup_keys.py         生成密钥对并给 chrome.dll 打补丁
cloak_env.py          CloakBrowser 启动封装（注入二进制路径、跳过校验）
cloak_cjk3.py         中文字体注入（CloakBrowser 内核裁掉了 CJK 字体渲染）
run_cjk.py            字体注入的独立测试入口
state.example.json    state.json 的模板
```

## 已知限制

**单会话**。所有请求投递到同一个 `conversation_id`，上下文由服务端维护。OpenAI 客户端的 `messages[]` 历史会被忽略，只取最后一条 user 消息。

**Agent 语义**。SureThing 是 Agent 而非纯 LLM，一次提问可能触发多步工具调用，延迟和 credits 消耗都不固定。

**cookie 会过期**。过期后重跑 `login_cookie.py`。

**CloakBrowser 内核版本冻结**。`CLOAKBROWSER_AUTO_UPDATE=false` 必须保持，一旦自动更新会下载原版内核，把补丁覆盖掉。

## 参考：逆向出来的接口

```
认证     Cookie: __Secure-better-auth.session_token=<token>.<sig>
         从 CDP Network.getAllCookies 取，HttpOnly

会话     GET /api/projects → projects[].conversation_id

切档     PATCH /api/projects/{id}
         {"model_tier": "smart"}

发消息   POST /api/assistant/stream-v2
         {"conversation_id": "...", "message": "纯字符串"}
         ⚠ message 必须是字符串，传对象会 500

响应     202 {"accepted": true, "conversation_id": "...",
              "user_message_id": "...", "assistant_message_id": "..."}

接收     WS wss://ws.surething.io/connection/websocket (Centrifugo 6.7)
         connect → subscribe conversation:<id>
         ui-message-stream → text-start / text-delta / text-end
         turn.completed
         正文外包 <bubble>...</bubble>，桥接层剥掉
```

## 许可

仅供个人学习与本地测试使用。SureThing 的服务条款与 credits 计费规则由官方决定，使用前请自行确认。
