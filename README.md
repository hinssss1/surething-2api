# surething-2api

把 SureThing 的 Agent 对话包装成本地 OpenAI 兼容端点，让任何支持 OpenAI 接口的客户端都能直接调用。

## 功能

- 标准 `POST /v1/chat/completions`，支持流式与非流式
- 支持 SureThing 的四档模型切换
- 单文件桥接服务，无数据库依赖

## 环境要求

- Python 3.10+
- Windows / macOS / Linux
- 一个 SureThing 账号（免费档即可，Ultra 档需付费订阅）

## 安装

```bash
git clone https://github.com/hinssss1/surething-2api.git
cd surething-2api
pip install -r requirements.txt
```

## 配置

### 1. 准备浏览器内核

本项目需要 CloakBrowser 的 stealth Chromium。把它下载解压到任意目录，然后用项目脚本初始化：

```bash
python setup_keys.py --patch "<内核目录>/chrome.dll"
```

完成后会生成 `priv.pem` 和 `pub.bin`。这两个文件请妥善保管，不要提交或外传。

### 2. 启动授权服务

```bash
python license_server.py
```

Windows 下可直接双击 `start_license.bat`。

该服务需要在后台常驻，**不要关闭**。建议单独开一个终端窗口。

### 3. 设置内核路径

告诉程序内核在哪里。二选一：

```bash
# 方式一：环境变量
set CLOAK_BIN=D:\your-path\chromium-xxx\chrome.exe

# 方式二：直接编辑 cloak_env.py 里的 _BIN_CANDIDATES
```

### 4. 登录

```bash
python login_cookie.py
```

会弹出浏览器，用你的 SureThing 账号登录。登录成功后凭证自动保存到 `state.json`。

### 5. 启动服务

```bash
python surething_openai.py
```

看到下面这段就说明起来了：

```
============================================================
SureThing 2API
  base_url : http://127.0.0.1:8000/v1
  api_key  : any
  model    : surething-agent
============================================================
```

## 使用

### Python

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8000/v1",
    api_key="any",
)

resp = client.chat.completions.create(
    model="surething-smart",
    messages=[{"role": "user", "content": "你好"}],
)
print(resp.choices[0].message.content)
```

### 流式

```python
stream = client.chat.completions.create(
    model="surething-smart",
    messages=[{"role": "user", "content": "数到三"}],
    stream=True,
)
for chunk in stream:
    delta = chunk.choices[0].delta.content
    if delta:
        print(delta, end="", flush=True)
```

### curl

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer any" \
  -d '{
    "model": "surething-smart",
    "messages": [{"role": "user", "content": "hello"}]
  }'
```

### 兼容的客户端

任何支持自定义 `base_url` 的 OpenAI 客户端都能用：

- Cherry Studio、ChatBox、NextChat 等桌面客户端
- LangChain、LlamaIndex 等框架
- Cursor、Cline 等编辑器插件

填 `http://127.0.0.1:8000/v1`，api key 随便填。

## 模型档位

| model | 说明 | 消耗 |
|---|---|---|
| `surething-ultra` | 最强，需付费订阅 | 高 |
| `surething-smart` | 默认档，日常推理 | 标准 |
| `surething-standard` | 速度优先 | 较低 |
| `surething-lite` | 最省，高频轻量任务 | 最低 |

不指定或填 `surething-agent` 时，跟随你在网页端选择的档位。

**切换档位是全局设置**，会影响网页端显示。并发调用不同档位会互相覆盖，混用请谨慎。

## 部署到服务器

服务默认监听 `127.0.0.1:8000`，只接受本机连接。

要让外部访问，改 `surething_openai.py` 最后一行的 `host`：

```python
uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
```

⚠️ 改成 `0.0.0.0` 之前，建议先加一层反向代理和访问控制，避免额度被他人消耗。

服务器上同步部署需要：

1. 把整个项目目录传上去（含 `state.json`、`priv.pem`、`pub.bin`）
2. 内核目录也传上去，路径与 `cloak_env.py` 中配置一致
3. 先起 `license_server.py`，再起 `surething_openai.py`

用 systemd 或 supervisor 托管两个进程，确保授权服务先于主服务启动。

## 常见问题

**启动报 `license server unreachable`**

授权服务没起，或起了多个实例。确认只有一个在跑：

```bash
# Windows
netstat -ano | findstr :8010
```

只应该看到一行 LISTENING。多行说明有重复实例，全部杀掉重启。

**请求返回 401**

`state.json` 里的凭证过期了。重新跑一次 `python login_cookie.py`。

**中文显示成方块**

本服务不涉及页面渲染，不影响 API 输出。如果是在浏览器里看，属于字体问题，与接口无关。

**`surething-ultra` 报 402**

Ultra 档需要付费订阅，免费账号用不了。换 `surething-smart` 或以下档位。

**响应慢**

SureThing 是 Agent 而非纯模型，一次提问可能触发多步工具调用。延迟通常十几秒到一分钟不等。

## 文件说明

```
surething_openai.py   桥接服务，启动入口
license_server.py     授权服务，需常驻
login_cookie.py       登录并保存凭证
setup_keys.py         初始化密钥
cloak_env.py          内核配置
cloak_cjk3.py         中文字体支持
start_license.bat     Windows 一键启动授权服务
run_cjk.py            字体测试工具
state.example.json    凭证模板
```

## 注意

仅供个人学习与本地测试。SureThing 的服务条款、额度计费规则由官方决定，使用前请自行确认。账号额度消耗与本项目无关。
