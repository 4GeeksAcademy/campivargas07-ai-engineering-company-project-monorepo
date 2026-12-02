from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import Engine
from sqlmodel import Session

from app.database import get_db_engine
from app.domains.agent.streaming import stream_agent_query
from app.domains.access.policy import AccessContext, access_context
from app.domains.auth.dependencies import get_current_user
from app.domains.chat.pubsub import get_session_channel
from app.domains.chat.service import (
    append_chat_message,
    create_chat_session,
    get_chat_messages,
    get_chat_session,
    validate_chat_session,
    update_chat_message,
    update_session_status,
)

router = APIRouter(prefix="/chat", tags=["chat"])


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    location_id: str = Field(min_length=1, max_length=32)


@router.post("/sessions", dependencies=[Depends(access_context)])
def create_session(body: CreateSessionRequest, current_user: dict = Depends(get_current_user)):
    try:
        session = create_chat_session(current_user, body.location_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return session


@router.get("/sessions/{session_id}", dependencies=[Depends(access_context)])
def get_session(session_id: str, current_user: dict = Depends(get_current_user)):
    session = get_chat_session(session_id)
    if session is None or not validate_chat_session(session, current_user):
        raise HTTPException(status_code=404, detail="Sesión no encontrada")
    messages = get_chat_messages(session_id)
    return {"session": session, "messages": messages}


async def _authenticate_websocket(
    websocket: WebSocket, engine: Engine
) -> tuple[dict[str, Any] | None, str | None, str | None]:
    async def resolve(token: str) -> dict:
        with Session(engine) as db:
            user = await get_current_user(token, db)
            access_context(user)
            return user

    # Query string auth
    token = websocket.query_params.get("token")
    session_id = websocket.query_params.get("session_id")
    if token:
        try:
            user = await resolve(token)
            return user, session_id, token
        except HTTPException:
            pass
    # First-frame auth with timeout
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=5.0)
        frame = json.loads(raw)
        data = frame.get("data") if isinstance(frame, dict) else None
        if isinstance(data, dict) and frame.get("event") == "auth":
            token = data.get("token")
            session_id = session_id or data.get("session_id")
            user = await resolve(token or "")
            await websocket.send_json({"event": "auth_ok", "data": {}})
            return user, session_id, token
    except (HTTPException, asyncio.TimeoutError, json.JSONDecodeError, WebSocketDisconnect):
        pass
    return None, session_id, None


async def _check_websocket_access(
    token: str, engine: Engine, initial_context: AccessContext, session_id: str
) -> None:
    with Session(engine) as db:
        user = await get_current_user(token, db)
        if access_context(user) != initial_context:
            raise HTTPException(status_code=403, detail="Assignment changed")
        session = get_chat_session(session_id)
        if session is None or not validate_chat_session(session, user):
            raise HTTPException(status_code=403, detail="Chat access revoked")


def _websocket_engine() -> Engine:
    return get_db_engine()


def _allowed_websocket_origins() -> set[str]:
    raw = os.environ.get(
        "WS_ALLOWED_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3001,http://127.0.0.1:3001",
    )
    return {item.strip() for item in raw.split(",") if item.strip()}


@router.websocket("/ws")
async def websocket_chat(websocket: WebSocket, engine: Engine = Depends(_websocket_engine)):
    await websocket.accept()
    origin = websocket.headers.get("origin")
    if origin is not None and origin not in _allowed_websocket_origins():
        await websocket.send_json({"event": "error", "data": {"code": "forbidden_origin", "message": "Origen no permitido"}})
        await websocket.close(code=4403)
        return
    user, session_id, token = await _authenticate_websocket(websocket, engine)
    if user is None or token is None:
        await websocket.send_json({"event": "error", "data": {"code": "unauthorized", "message": "Autenticación requerida"}})
        await websocket.close(code=4401)
        return
    if not session_id:
        await websocket.send_json({"event": "error", "data": {"code": "missing_session", "message": "session_id requerido"}})
        await websocket.close(code=4400)
        return

    session = get_chat_session(session_id)
    if session is None or not validate_chat_session(session, user):
        await websocket.send_json({"event": "error", "data": {"code": "forbidden", "message": "Sesión no encontrada o ajena"}})
        await websocket.close(code=4403)
        return

    channel = get_session_channel(session_id)
    subscriber = await channel.subscribe()
    # Send snapshot first.
    messages = get_chat_messages(session_id)
    await websocket.send_json({
        "event": "session_snapshot",
        "data": {"session_id": session_id, "status": session.get("status"), "messages": messages, "active_generation": channel.active_generation},
    })

    initial_context = access_context(user)

    async def check_access():
        await _check_websocket_access(token, engine, initial_context, session_id)

    async def watch_access():
        while True:
            await asyncio.sleep(1)
            await check_access()

    receive_task = asyncio.create_task(_receive_loop(websocket, session_id, user, channel, token, check_access))
    send_task = asyncio.create_task(_send_loop(websocket, subscriber, session_id, check_access))
    watch_task = asyncio.create_task(watch_access())
    tasks = {receive_task, send_task, watch_task}
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.gather(*pending, return_exceptions=True)
        revoked = False
        for task in done:
            try:
                task.result()
            except HTTPException:
                revoked = True
            except WebSocketDisconnect:
                pass
        if revoked:
            if channel.generation_task is not None and not channel.generation_task.done():
                channel.generation_task.cancel()
                with anyio.CancelScope(shield=True):
                    await asyncio.gather(channel.generation_task, return_exceptions=True)
            await websocket.send_json({"event": "error", "data": {"code": "authorization_revoked", "message": "Acceso revocado"}})
            await websocket.close(code=4403)
    finally:
        with anyio.CancelScope(shield=True):
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await channel.unsubscribe(subscriber)


async def _receive_loop(
    websocket: WebSocket, session_id: str, user: dict, channel, token: str,
    check_access: Callable[[], Awaitable[None]],
) -> None:
    while True:
        text = await websocket.receive_text()
        await check_access()
        if len(text) > 8192:
            await channel.publish({"event": "error", "data": {"session_id": session_id, "code": "frame_too_large", "message": "Frame demasiado grande"}})
            continue
        try:
            frame = json.loads(text)
        except json.JSONDecodeError:
            await channel.publish({"event": "error", "data": {"session_id": session_id, "code": "invalid_frame", "message": "Frame inválido"}})
            continue
        event = frame.get("event")
        data = frame.get("data") or {}
        if event == "user_message":
            await _handle_user_message(session_id, user, channel, data, token, check_access)
        elif event == "interrupt_requested":
            await _handle_interrupt(session_id, user, channel, data, token, check_access)
        else:
            await channel.publish({"event": "error", "data": {"session_id": session_id, "code": "unknown_event", "message": "Evento no soportado"}})


async def _handle_user_message(
    session_id: str, user: dict, channel, data: dict, token: str,
    check_access: Callable[[], Awaitable[None]],
) -> None:
    from app.common.rate_limit import check_rate_limit

    text = str(data.get("text", "")).strip()
    if not text:
        await channel.publish({"event": "error", "data": {"session_id": session_id, "code": "empty_message", "message": "Mensaje vacío"}})
        return
    user_key = str(user.get("uuid") or user.get("id") or "unknown")
    allowed, retry_after = check_rate_limit(f"ws-agent:{user_key}", int(__import__("os").environ.get("RATE_LIMIT_AGENT_PER_MINUTE", "20")), 60.0)
    if not allowed:
        await channel.publish({"event": "error", "data": {"session_id": session_id, "code": "rate_limited", "message": "Demasiadas solicitudes al agente. Inténtalo más tarde.", "retry_after": int(retry_after) + 1}})
        return
    # If a generation is active, treat as implicit interrupt with new_input.
    if channel.active_generation is not None:
        await _handle_interrupt(session_id, user, channel, {"generation_id": channel.active_generation, "new_input": text}, token, check_access)
        return
    from uuid import uuid4

    message_id = f"msg-{uuid4().hex[:12]}"
    generation_id = f"gen-{uuid4().hex[:12]}"
    append_chat_message(session_id=session_id, message_id=message_id, role="user", content=text, status="complete", is_complete=True)

    await channel.publish({"event": "user_message", "data": {"session_id": session_id, "message_id": message_id, "text": text}})

    # Start generation task.
    channel.active_generation = generation_id
    assistant_message_id = f"msg-{uuid4().hex[:12]}"
    append_chat_message(session_id=session_id, message_id=assistant_message_id, role="assistant", content="", status="streaming", is_complete=False, generation_id=generation_id)

    async def _run_generation():
        accumulated: list[str] = []
        seq = 0
        cancelled = False
        try:
            async def on_token(token: str, sequence: int, deterministic: bool):
                nonlocal seq
                await check_access()
                seq = sequence
                accumulated.append(token)
                await channel.publish({
                    "event": "token_chunk",
                    "data": {
                        "session_id": session_id,
                        "message_id": assistant_message_id,
                        "generation_id": generation_id,
                        "token": token,
                        "sequence": sequence,
                    },
                })

            result = await stream_agent_query(
                text,
                thread_id=session_id,
                conversation_id=session_id,
                user_uuid=user.get("uuid"),
                delegated_token=token,
                on_token=on_token,
            )
            answer = result.get("answer", "")
            # Ensure full content persisted.
            from datetime import datetime, timezone as _tz
            update_chat_message(message_id=assistant_message_id, content=answer, status="complete", is_complete=True, completed_at=datetime.now(_tz.utc).isoformat())
            channel.active_generation = None
            await channel.publish({
                "event": "generation_completed",
                "data": {
                    "session_id": session_id,
                    "message_id": assistant_message_id,
                    "generation_id": generation_id,
                    "route": result.get("route"),
                    "memory_proposal": result.get("memory_proposal"),
                },
            })
        except asyncio.CancelledError:
            cancelled = True
            partial = "".join(accumulated)
            update_chat_message(message_id=assistant_message_id, content=partial, status="interrupted", is_complete=False)
            channel.active_generation = None
            await channel.publish({
                "event": "generation_interrupted",
                "data": {
                    "session_id": session_id,
                    "message_id": assistant_message_id,
                    "generation_id": generation_id,
                    "status": "interrupted",
                },
            })
            raise
        except Exception as exc:
            channel.active_generation = None
            update_chat_message(message_id=assistant_message_id, content="".join(accumulated), status="complete", is_complete=True)
            await channel.publish({"event": "error", "data": {"session_id": session_id, "code": "generation_failed", "message": "Error interno al generar la respuesta."}})

    task = asyncio.create_task(_run_generation())
    channel.generation_task = task


async def _handle_interrupt(
    session_id: str, user: dict, channel, data: dict, token: str,
    check_access: Callable[[], Awaitable[None]],
) -> None:
    generation_id = data.get("generation_id") or channel.active_generation
    new_input = str(data.get("new_input", "")).strip()
    if channel.active_generation is None or generation_id != channel.active_generation:
        return
    if channel.generation_task is not None and not channel.generation_task.done():
        channel.generation_task.cancel()
        try:
            await channel.generation_task
        except (asyncio.CancelledError, Exception):
            pass
    channel.generation_task = None
    if new_input:
        await _handle_user_message(session_id, user, channel, {"text": new_input}, token, check_access)


async def _send_loop(
    websocket: WebSocket, subscriber, session_id: str, check_access: Callable[[], Awaitable[None]]
) -> None:
    while True:
        event = await subscriber.get()
        await check_access()
        await websocket.send_json(event)