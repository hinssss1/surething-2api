# -*- coding: utf-8 -*-
"""SureThing → OpenAI 兼容 API（2API）

架构（纯 HTTP + WebSocket，不依赖 Playwright 运行时）：
  1. 登录一次拿 session_token（明文存在 state.json）
  2. 用 httpx 发 POST /api/assistant/stream-v2
  3. 用 websockets 订阅 Centrifugo，把 ui-message-stream 转成 OpenAI SSE

前置：
  pip install fastapi uvicorn httpx websockets
  python login_surething.py     # 登录一次，生成 state.json
  python surething_openai.py    # 启动桥接

客户端：
  base_url = http://127.0.0.1:8000/v1
  api_key  = 任意
  model    = surething-agent
"""
import asyncio
import json
import os
import re
import sys
import time
import uuid

import httpx
import websockets

BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, "state.json")

API = "https://surething.io"
WS_URL = "wss://ws.surething.io/connection/websocket"
PROJECT_ID = None  # 从 state.json 读取；这里不建议硬编码，避免泄露账号信息

STRIP_TAG = re.compile(r"</?(bubble|tool|artifact|card|suggestions|item)[^>]*>")

# OpenAI model 名 → SureThing model_tier
MODEL_TIER_MAP = {
    "surething-ultra": "ultra",
    "surething-smart": "smart",
    "surething-standard": "standard",
    "surething-lite": "lite",
    "ultra": "ultra",
    "smart": "smart",
    "standard": "standard",
    "lite": "lite",
}


def resolve_tier(model: str):
    """把 OpenAI 里的 model 名映射成 SureThing 的 model_tier。"""
    return MODEL_TIER_MAP.get((model or "").lower().strip())


def strip_render_tags(s: str) -> str:
    return STRIP_TAG.sub("", s or "")


class SureThing:
    def __init__(self, state: dict):
        self.cookie = state["cookie"]
        self.project_id = state.get("project_id") or PROJECT_ID
        if not self.project_id:
            raise ValueError(
                "state.json 缺少 project_id。运行 login_cookie.py 重新登录即可自动写入。")
        self.conversation_id = state.get("conversation_id")
        self.model_tier = "smart"
        self.headers = {
            "Cookie": self.cookie,
            "Content-Type": "application/json",
            "Origin": API,
            "Referer": f"{API}/p/{self.project_id}",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/158.0.0.0 Safari/537.36",
        }

    async def ensure_conversation(self, client: httpx.AsyncClient) -> str:
        # 先从 projects 响应拿（它直接带 conversation_id，最可靠）
        r = await client.get(f"{API}/api/projects", headers=self.headers)
        if r.status_code == 200:
            for p in r.json().get("projects", []):
                if p.get("id") == self.project_id and p.get("conversation_id"):
                    self.conversation_id = p["conversation_id"]
                    self.model_tier = p.get("model_tier", "smart")
                    return self.conversation_id
        if self.conversation_id:
            return self.conversation_id
        raise RuntimeError("拿不到 conversation_id，检查 PROJECT_ID 或 cookie 是否过期")

    async def set_tier(self, client: httpx.AsyncClient, tier: str) -> bool:
        """切换项目的 model_tier。PATCH /api/projects/{id}"""
        if not tier:
            return False
        r = await client.patch(
            f"{API}/api/projects/{self.project_id}",
            json={"model_tier": tier},
            headers=self.headers)
        if r.status_code == 200:
            print(f"[st] model_tier -> {tier}")
            self.model_tier = tier
            return True
        print(f"[st] 切换 tier 失败: {r.status_code} {r.text[:120]}")
        return False

    async def stream(self, prompt: str, model: str, tier: str = None):
        """生成 OpenAI SSE 格式的 chunk。"""
        tier = tier or resolve_tier(model)
        async with httpx.AsyncClient(timeout=60) as client:
            conv_id = await self.ensure_conversation(client)

            # 切换模型档位（PATCH 项目设置）
            if tier:
                await self.set_tier(client, tier)

            # 先拿 WS 的 connection token
            r = await client.get(f"{API}/api/events/centrifugo/connection-token",
                                 headers=self.headers)
            r.raise_for_status()
            ws_token = r.json().get("token")

            # 再拿 conversation 订阅 token
            r2 = await client.get(f"{API}/api/events/centrifugo/subscription-token",
                                  params={"type": "conversation",
                                          "conversationId": conv_id},
                                  headers=self.headers)
            sub_token = r2.json().get("token") if r2.status_code == 200 else None

            # 连 WS 并订阅
            frames = asyncio.Queue()
            ws_ready = asyncio.Event()

            async def ws_worker():
                async with websockets.connect(WS_URL, max_size=None) as ws:
                    await ws.send(json.dumps(
                        {"connect": {"token": ws_token, "name": "web"},
                         "id": 1}))
                    await ws.recv()  # connect 响应
                    await ws.send(json.dumps(
                        {"subscribe": {"channel": f"conversation:{conv_id}",
                                       "token": sub_token, "positioned": True,
                                       "recoverable": True, "flag": 1},
                         "id": 2}))
                    ws_ready.set()
                    while True:
                        raw = await ws.recv()
                        try:
                            d = json.loads(raw)
                        except Exception:
                            continue
                        push = d.get("push")
                        if not push:
                            continue
                        if push.get("channel") == f"conversation:{conv_id}":
                            await frames.put(
                                push.get("pub", {}).get("data", {}))

            ws_task = asyncio.create_task(ws_worker())
            try:
                await asyncio.wait_for(ws_ready.wait(), timeout=20)
            except asyncio.TimeoutError:
                ws_task.cancel()
                raise RuntimeError("WS 订阅超时")

            # 发消息。注意 message 是纯字符串，不是对象——
            # 传对象会触发服务端 500 INTERNAL_ERROR。
            body = {
                "conversation_id": conv_id,
                "message": prompt,
            }
            resp = await client.post(f"{API}/api/assistant/stream-v2",
                                     json=body, headers=self.headers)
            print("[st] stream-v2 ->", resp.status_code, resp.text[:150])

            created = int(time.time())
            chunk_id = "chatcmpl-" + uuid.uuid4().hex[:24]
            sent_role = False
            deadline = time.time() + 180

            try:
                while time.time() < deadline:
                    try:
                        ev = await asyncio.wait_for(frames.get(), timeout=10)
                    except asyncio.TimeoutError:
                        continue
                    etype = ev.get("type")
                    data = ev.get("data", {})
                    if etype == "ui-message-stream":
                        st = data.get("type")
                        if st == "text-start" and not sent_role:
                            yield _chunk(chunk_id, created, model,
                                         {"role": "assistant"})
                            sent_role = True
                        elif st == "text-delta":
                            txt = strip_render_tags(data.get("delta"))
                            if txt:
                                yield _chunk(chunk_id, created, model,
                                             {"content": txt})
                    elif etype == "turn.completed":
                        yield _chunk(chunk_id, created, model, {}, "stop")
                        yield "data: [DONE]\n\n"
                        return
            finally:
                ws_task.cancel()


def _chunk(cid, created, model, delta, finish=None):
    p = {"id": cid, "object": "chat.completion.chunk",
         "created": created, "model": model,
         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    return "data: " + json.dumps(p, ensure_ascii=False) + "\n\n"


def build_app():
    from fastapi import FastAPI, Request
    from fastapi.responses import StreamingResponse, JSONResponse

    if not os.path.exists(STATE_FILE):
        sys.exit("缺少 state.json，请先运行 python login_surething.py")

    state = json.load(open(STATE_FILE, encoding="utf-8"))
    st = SureThing(state)
    app = FastAPI(title="SureThing 2API")

    @app.get("/v1/models")
    def models():
        # SureThing 的四档 model_tier（对应 UI 里的 MODEL 选择器）
        now = int(time.time())
        return {"object": "list", "data": [
            {"id": "surething-ultra", "object": "model", "created": now,
             "owned_by": "surething", "meta": {"tier": "ultra", "model": "Fable 5.2", "cost": "2x credits"}},
            {"id": "surething-smart", "object": "model", "created": now,
             "owned_by": "surething", "meta": {"tier": "smart", "model": "Opus 5.5", "cost": "1x credits"}},
            {"id": "surething-standard", "object": "model", "created": now,
             "owned_by": "surething", "meta": {"tier": "standard", "model": "Sonnet 5.5", "cost": "0.5x credits"}},
            {"id": "surething-lite", "object": "model", "created": now,
             "owned_by": "surething", "meta": {"tier": "lite", "model": "GPT-6 Luna", "cost": "0.05x credits"}},
            {"id": "surething-agent", "object": "model", "created": now,
             "owned_by": "surething", "meta": {"tier": None, "note": "跟随项目当前设置"}},
        ]}

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        body = await request.json()
        msgs = body.get("messages", [])
        stream = body.get("stream", False)
        model = body.get("model", "surething-agent")

        prompt = ""
        for m in reversed(msgs):
            if m.get("role") == "user":
                c = m.get("content")
                prompt = c if isinstance(c, str) else json.dumps(
                    c, ensure_ascii=False)
                break
        if not prompt:
            return JSONResponse({"error": "no user message"}, status_code=400)

        if stream:
            async def gen():
                async for ch in st.stream(prompt, model):
                    yield ch
            return StreamingResponse(gen(), media_type="text/event-stream")

        parts, finish = [], "stop"
        async for ch in st.stream(prompt, model):
            if ch.startswith("data: [DONE]"):
                continue
            try:
                d = json.loads(ch[6:].strip())
                c0 = d["choices"][0]
                if c0["delta"].get("content"):
                    parts.append(c0["delta"]["content"])
                if c0.get("finish_reason"):
                    finish = c0["finish_reason"]
            except Exception:
                pass
        return {"id": "chatcmpl-" + uuid.uuid4().hex[:24],
                "object": "chat.completion", "created": int(time.time()),
                "model": model,
                "choices": [{"index": 0,
                             "message": {"role": "assistant",
                                         "content": "".join(parts)},
                             "finish_reason": finish}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0,
                          "total_tokens": 0}}

    return app


if __name__ == "__main__":
    import uvicorn
    app = build_app()
    print("=" * 60)
    print("SureThing 2API")
    print("  base_url : http://127.0.0.1:8000/v1")
    print("  api_key  : any")
    print("  model    : surething-agent")
    print("=" * 60)
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
