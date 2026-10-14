"""OpenGateway 대화 모델 호출 — 앞단 스트리밍(꼬리 지연 대비 동시 요청)과 백엔드 단발 호출."""

import asyncio
import json
import logging
from typing import AsyncIterator, Optional

import aiohttp

from . import config

logger = logging.getLogger(__name__)

# 딥시크 ultrafast 는 기본값이 「생각 후 답」이라 음성에선 첫 글자가 1초 넘게 늦다. 이 둘을 같이 넣어야 꺼진다.
_THINKING_OFF = {
    "thinking": {"type": "disabled"},
    "chat_template_kwargs": {"thinking": False, "enable_thinking": False},
}


def _body(model: str, messages: list[dict], **extra) -> dict:
    body = {"model": model, "messages": messages, **extra}
    if model.startswith("deepseek/"):
        body.update(_THINKING_OFF)
    return body


def _headers() -> dict:
    return {"Authorization": f"Bearer {config.llm_key()}"}


async def _stream_one(http: aiohttp.ClientSession, model: str, messages: list[dict], max_tokens: int) -> AsyncIterator[str]:
    body = _body(model, messages, stream=True, max_tokens=max_tokens, temperature=0.8)
    timeout = aiohttp.ClientTimeout(total=30, sock_read=15)
    async with http.post(f"{config.llm_base()}/chat/completions", json=body, headers=_headers(), timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError(f"{model} {r.status} {(await r.text())[:200]}")
        async for raw in r.content:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                return
            try:
                content = json.loads(data)["choices"][0].get("delta", {}).get("content")
            except (KeyError, IndexError, json.JSONDecodeError):
                continue
            if content:
                yield content


async def stream_front(http: aiohttp.ClientSession, messages: list[dict], max_tokens: int = 200) -> AsyncIterator[str]:
    """첫 모델이 hedge 시간 안에 첫 글자를 못 내거나 실패하면 다음 모델을 띄우고, 먼저 말을 꺼낸 쪽만 이어 쓴다."""
    models = config.front_models()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    tasks: list[asyncio.Task] = []
    ended: set[int] = set()
    winner: Optional[int] = None

    async def pump(idx: int, model: str) -> None:
        try:
            async for chunk in _stream_one(http, model, messages, max_tokens):
                await queue.put((idx, chunk))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("[실시간] 앞단 %s 실패: %s", model, e)
        await queue.put((idx, None))

    def launch_next() -> None:
        idx = len(tasks)
        tasks.append(asyncio.create_task(pump(idx, models[idx])))

    launch_next()
    deadline = loop.time() + config.hedge_seconds()
    try:
        while True:
            can_hedge = winner is None and len(tasks) < len(models)
            try:
                if can_hedge:
                    idx, chunk = await asyncio.wait_for(queue.get(), max(0.0, deadline - loop.time()))
                else:
                    idx, chunk = await queue.get()
            except asyncio.TimeoutError:
                logger.warning("[실시간] %s 첫 글자 지연 — %s 동시 요청", models[len(tasks) - 1], models[len(tasks)])
                launch_next()
                deadline = loop.time() + config.hedge_seconds()
                continue
            if chunk is None:
                ended.add(idx)
                if idx == winner:
                    return
                if winner is None:
                    if len(tasks) < len(models):
                        launch_next()
                        deadline = loop.time() + config.hedge_seconds()
                    elif len(ended) == len(tasks):
                        return
                continue
            if winner is None:
                winner = idx
                for j, t in enumerate(tasks):
                    if j != idx:
                        t.cancel()
            if idx == winner:
                yield chunk
    finally:
        for t in tasks:
            t.cancel()


async def complete(http: aiohttp.ClientSession, model: str, messages: list[dict], **extra) -> dict:
    timeout = aiohttp.ClientTimeout(total=45)
    async with http.post(f"{config.llm_base()}/chat/completions", json=_body(model, messages, **extra),
                         headers=_headers(), timeout=timeout) as r:
        if r.status != 200:
            raise RuntimeError(f"{model} {r.status} {(await r.text())[:200]}")
        data = await r.json()
    return data["choices"][0]["message"]
