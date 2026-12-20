import asyncio
import logging
import os
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, StringConstraints

from .asr import Whisper
from .store import Store
from .webhook import deliver, parse_url

logger = logging.getLogger(__name__)
BYTES_PER_MS = 32  # mono PCM16LE at 16 kHz
MAX_FRAME = 32768
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class Source(BaseModel):
    name: Name


class App(Source):
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2048)]


class Grant(BaseModel):
    source_id: str
    app_id: str
    allowed: bool


def admin(authorization: str = Header("")):
    expected = "Bearer " + os.environ["ADMIN_TOKEN"]
    if not secrets.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(401, "管理密钥无效")


def create_app(transcribe=None):
    recognize = transcribe or Whisper()

    @asynccontextmanager
    async def lifespan(api):
        if len(os.getenv("ADMIN_TOKEN", "").strip()) < 24:
            raise RuntimeError("Set ADMIN_TOKEN to a random secret (at least 24 characters)")
        seconds = int(os.getenv("MAX_SECONDS", "60"))
        if not 1 <= seconds <= 300:
            raise RuntimeError("MAX_SECONDS must be 1..300")
        path = Path(os.getenv("DB_PATH", "var/anywhere.sqlite"))
        path.parent.mkdir(parents=True, exist_ok=True)
        api.state.store = Store(path)
        api.state.max_ms = seconds * 1000
        api.state.allow_local = os.getenv("ALLOW_LOCAL_WEBHOOKS") == "1"
        api.state.asr_lock = asyncio.Lock()
        api.state.active = set()
        worker = asyncio.create_task(deliver(api.state.store, api.state.allow_local))
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
            api.state.store.db.close()

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    guard = [Depends(admin)]

    @api.get("/")
    async def console():
        return FileResponse(
            Path(__file__).with_name("index.html"),
            headers={
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
            },
        )

    @api.get("/api/state", dependencies=guard)
    async def state():
        return {
            **api.state.store.state(),
            "max_ms": api.state.max_ms,
            "allow_local": api.state.allow_local,
        }

    @api.post("/api/sources", dependencies=guard, status_code=201)
    async def register_source(item: Source):
        return api.state.store.add_source(item.name)

    @api.post("/api/apps", dependencies=guard, status_code=201)
    async def register_app(item: App):
        try:
            parse_url(item.url, api.state.allow_local)
        except ValueError:
            raise HTTPException(422, "请检查回调地址，默认仅支持公网 HTTPS")
        return api.state.store.add_app(item.name, item.url)

    @api.put("/api/grants", dependencies=guard)
    async def grant(item: Grant):
        try:
            api.state.store.authorize(item.source_id, item.app_id, item.allowed)
        except sqlite3.IntegrityError:
            raise HTTPException(404, "音源或应用不存在")
        return {"ok": True}

    @api.delete("/api/{kind}/{uid}", dependencies=guard)
    async def remove(kind: Literal["apps", "sources"], uid: str):
        api.state.store.remove(kind, uid)
        return {"ok": True}

    @api.websocket("/v1/audio")
    async def stream(ws: WebSocket):
        store = api.state.store
        auth = ws.headers.get("authorization", "")
        source = store.source(auth[7:]) if auth.startswith("Bearer ") else None
        if not source:
            await ws.close(code=1008)
            return

        async def error(reason, code=1008):
            await ws.send_json({"type": "error", "error": reason})
            await ws.close(code=code)

        await ws.accept()
        active = api.state.active
        if source in active or len(active) >= 8:
            return await error("busy", 1013)
        active.add(source)
        try:
            initial = store.recipients(source)
            max_ms = api.state.max_ms
            await ws.send_json({"type": "ready", "max_ms": max_ms, "sample_rate": 16000})
            deadline = time.monotonic() + max_ms / 1000 + 10
            pcm = bytearray()
            while True:
                msg = await asyncio.wait_for(ws.receive(), min(10, deadline - time.monotonic()))
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("text") == "end":
                    break
                frame = msg.get("bytes")
                if not frame or len(frame) % 2 or len(frame) > MAX_FRAME:
                    return await error("invalid_frame")
                if len(pcm) + len(frame) > max_ms * BYTES_PER_MS:
                    return await error("too_long", 1009)
                pcm.extend(frame)
            if not pcm:
                return await error("empty_audio")
            async with api.state.asr_lock:
                if not store.source(auth[7:]):
                    return await error("revoked")
                try:
                    text = await asyncio.to_thread(recognize, pcm)
                except Exception:
                    logger.exception("Transcription failed")
                    return await error("transcription_failed", 1011)
            if not store.source(auth[7:]):
                return await error("revoked")
            if not text:
                return await error("no_speech")
            event = {
                "type": "transcript",
                "id": uuid4().hex,
                "source_id": source,
                "duration_ms": len(pcm) // BYTES_PER_MS,
                "text": text,
            }
            queued = store.enqueue(event, initial)
            await ws.send_json({**event, "queued": queued})
            await ws.close()
        except TimeoutError:
            await error("timeout")
        except WebSocketDisconnect:
            pass
        finally:
            active.discard(source)

    return api


app = create_app()
