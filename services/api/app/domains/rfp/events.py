"""Server-Sent Events stream for RFP ticket arrivals (Parte 1 de 2)."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Optional

from fastapi import HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from app.database import get_db_engine
from app.domains.access.policy import access_context
from app.domains.auth.dependencies import get_current_user
from app.domains.rfp.models import RfpParticipant, RfpTicketEvent

logger = logging.getLogger(__name__)


def format_sse(event) -> str:
    lines: list[str] = []
    if event.id is not None:
        lines.append(f"id: {event.id}")
    lines.append("event: rfp_ticket_created")
    lines.append("data: " + json.dumps(event.payload, ensure_ascii=False))
    lines.append("")
    return "\n".join(lines) + "\n"


async def rfp_ticket_event_stream(
    request: Request,
    current_user: dict,
    last_event_id: Optional[str] = None,
):
    """Async generator yielding SSE frames for new RFP tickets."""
    yield ": connected\n\n"

    try:
        last_id = int(last_event_id) if last_event_id not in (None, "") else 0
    except (TypeError, ValueError):
        last_id = 0

    last_heartbeat = time.monotonic()
    initial_context = access_context(current_user)

    while True:
        if await request.is_disconnected():
            break

        auth_header = request.headers.get("authorization", "")
        if not auth_header.lower().startswith("bearer "):
            yield "event: error\ndata: {\"detail\":\"invalid_token\"}\n\n"
            break
        token_str = auth_header.split(" ", 1)[1].strip()
        try:
            engine = get_db_engine()
            with Session(engine) as session:
                user = await get_current_user(token_str, session)
                context = access_context(user)
                if context != initial_context:
                    yield "event: error\ndata: {\"detail\":\"assignment_changed\"}\n\n"
                    break
                rows = list(session.exec(
                    select(RfpTicketEvent)
                    .join(RfpParticipant, RfpParticipant.ticket_id == RfpTicketEvent.ticket_id)
                    .where(
                        RfpTicketEvent.id > last_id,
                        RfpParticipant.user_uuid == context.user_uuid,
                        RfpParticipant.department_id == context.department_id,
                    )
                    .order_by(RfpTicketEvent.id)
                    .limit(100)
                ).all())
        except HTTPException:
            yield "event: error\ndata: {\"detail\":\"authorization_revoked\"}\n\n"
            break
        except (RuntimeError, SQLAlchemyError):
            logger.exception("RFP event authorization failed")
            yield "event: error\ndata: {\"detail\":\"authorization_unavailable\"}\n\n"
            break

        delivered = False
        for row in rows:
            if row.id is not None:
                last_id = row.id
            yield format_sse(row)
            delivered = True

        now = time.monotonic()
        if (not delivered) and (now - last_heartbeat >= 15):
            yield ": keep-alive\n\n"
            last_heartbeat = now
        elif delivered:
            last_heartbeat = now

        await asyncio.sleep(1)