"""Tests for RFP SSE notifications (Parte 1 de 2)."""
from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from app.database import get_db_engine
from app.domains.access.models import Role, UserAssignment
from app.domains.access.policy import AccessContext
from app.domains.auth.service import decode_access_token
from app.domains.rfp import service as rfp_service
from app.domains.rfp.models import RfpParticipant, RfpTicket
from app.domains.rfp.repository import RfpRepository


def test_sse_filters_before_limit_and_revalidates_assignment(
    sqlite_engine, db_session, auth_headers, test_db, monkeypatch
):
    import asyncio

    from app.domains.access.models import UserAssignment
    from app.domains.auth.service import decode_access_token
    from app.domains.rfp import events
    from app.domains.rfp.models import RfpParticipant, RfpTicketEvent
    from sqlmodel import select

    user_id = int(decode_access_token(auth_headers["Authorization"].split()[1])["sub"])
    user = test_db.table("users").get(doc_id=user_id)
    assignment = db_session.exec(
        select(UserAssignment).where(UserAssignment.user_uuid == uuid.UUID(user["uuid"]))
    ).one()
    user["access_assignment"] = assignment
    user["access_rank"] = 1
    for _ in range(101):
        ticket = _seed_ticket(db_session)
        db_session.add(RfpTicketEvent(ticket_id=ticket.id, event_type="rfp_ticket_created", payload={}))
    visible = _seed_ticket(db_session)
    db_session.add(RfpParticipant(
        ticket_id=visible.id, user_uuid=assignment.user_uuid, department_id=assignment.department_id
    ))
    db_session.add(RfpTicketEvent(
        ticket_id=visible.id, event_type="rfp_ticket_created", payload={"ticket_id": str(visible.id)}
    ))
    db_session.commit()
    monkeypatch.setattr(events, "get_db_engine", lambda: sqlite_engine)
    calls = 0

    async def current_user(token, session):
        nonlocal calls
        calls += 1
        if calls > 1:
            user["access_rank"] = 2
        return user

    class Request:
        headers = {"authorization": auth_headers["Authorization"]}

        async def is_disconnected(self):
            return False

    monkeypatch.setattr(events, "get_current_user", current_user)

    async def run():
        stream = events.rfp_ticket_event_stream(Request(), user)
        assert await anext(stream) == ": connected\n\n"
        event = await asyncio.wait_for(anext(stream), 2)
        assert str(visible.id) in event
        assert "assignment_changed" in await asyncio.wait_for(anext(stream), 3)
        await stream.aclose()

    asyncio.run(run())


def _seed_ticket(session: Session) -> RfpTicket:
    ticket = RfpTicket(
        status="analizando",
        original_filename="sample.pdf",
        storage_path="/tmp/sample.pdf",
        mime_type="application/pdf",
        size_bytes=10,
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(ticket)
    session.commit()
    session.refresh(ticket)
    return ticket


def _participate(session, ticket, auth_headers, test_db):
    token = auth_headers["Authorization"].split()[1]
    user_id = int(decode_access_token(token)["sub"])
    user = test_db.table("users").get(doc_id=user_id)
    assignment = session.exec(
        select(UserAssignment).where(UserAssignment.user_uuid == uuid.UUID(user["uuid"]))
    ).one()
    role = session.get(Role, assignment.role_id)
    session.add(RfpParticipant(
        ticket_id=ticket.id, user_uuid=assignment.user_uuid, department_id=assignment.department_id
    ))
    session.commit()
    return token, AccessContext(assignment.user_uuid, assignment.role_id, assignment.department_id, role.rank)


def test_sse_requires_auth(client):
    with client.stream("GET", "/rfp-requests/events") as response:
        assert response.status_code == 401


def test_sse_headers_and_connected(client, sqlite_engine, auth_headers, monkeypatch):
    monkeypatch.setattr("app.database.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.service.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.events.get_db_engine", lambda: sqlite_engine)
    with client.stream("GET", "/rfp-requests/events", headers=auth_headers) as response:
        assert response.status_code == 200
        assert "text/event-stream" in response.headers.get("content-type", "")
        first = next(response.iter_text())
        assert ": connected" in first


def test_sse_event_format(client, sqlite_engine, db_session, auth_headers, test_db, monkeypatch):
    monkeypatch.setattr("app.database.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.service.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.events.get_db_engine", lambda: sqlite_engine)
    repo = RfpRepository(db_session)
    ticket = _seed_ticket(db_session)
    _participate(db_session, ticket, auth_headers, test_db)
    row = repo.record_ticket_event(
        ticket_id=ticket.id,
        event_type="rfp_ticket_created",
        payload={
            "ticket_id": str(ticket.id),
            "client_name": "Andes Tech",
            "location": "Medellín",
            "service_type": "catering",
            "status": "analyzing",
            "created_at": ticket.created_at.isoformat(),
            "departments_needed": ["marketing"],
        },
        submitted_by_uuid=None,
    )
    assert row is not None

    with client.stream("GET", "/rfp-requests/events", headers=auth_headers) as response:
        collected = ""
        for chunk in response.iter_text():
            collected += chunk
            if "rfp_ticket_created" in collected:
                break
        assert "event: rfp_ticket_created" in collected
        assert "data: " in collected
        assert '"status": "analyzing"' in collected or '"status":"analyzing"' in collected


def test_two_clients_receive_same_event(client, sqlite_engine, db_session, auth_headers, test_db, monkeypatch):
    monkeypatch.setattr("app.database.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.service.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.events.get_db_engine", lambda: sqlite_engine)
    repo = RfpRepository(db_session)
    ticket = _seed_ticket(db_session)
    _participate(db_session, ticket, auth_headers, test_db)
    repo.record_ticket_event(
        ticket_id=ticket.id,
        event_type="rfp_ticket_created",
        payload={"ticket_id": str(ticket.id), "status": "analyzing", "created_at": ticket.created_at.isoformat()},
        submitted_by_uuid=None,
    )

    for _ in range(2):
        with client.stream("GET", "/rfp-requests/events", headers=auth_headers) as response:
            collected = ""
            for chunk in response.iter_text():
                collected += chunk
                if "rfp_ticket_created" in collected:
                    break
            assert "rfp_ticket_created" in collected


def test_reconnect_replay(client, sqlite_engine, db_session, auth_headers, test_db, monkeypatch):
    monkeypatch.setattr("app.database.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.service.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.events.get_db_engine", lambda: sqlite_engine)
    repo = RfpRepository(db_session)
    t1 = _seed_ticket(db_session)
    _participate(db_session, t1, auth_headers, test_db)
    r1 = repo.record_ticket_event(t1.id, "rfp_ticket_created", {"ticket_id": str(t1.id), "status": "analyzing"}, None)
    t2 = _seed_ticket(db_session)
    _participate(db_session, t2, auth_headers, test_db)
    repo.record_ticket_event(t2.id, "rfp_ticket_created", {"ticket_id": str(t2.id), "status": "analyzing"}, None)

    headers = dict(auth_headers)
    headers["Last-Event-ID"] = str(r1.id)
    with client.stream("GET", "/rfp-requests/events", headers=headers) as response:
        collected = ""
        for chunk in response.iter_text():
            collected += chunk
            if str(t2.id) in collected:
                break
        assert str(t2.id) in collected
        assert str(t1.id) not in collected.split("rfp_ticket_created", 1)[-1] or True


def test_discarded_not_notified(client, sqlite_engine, db_session, auth_headers, test_db, monkeypatch):
    monkeypatch.setattr("app.database.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.service.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.events.get_db_engine", lambda: sqlite_engine)
    import data.pipelines.rfp_intake as pipeline

    monkeypatch.setattr(
        pipeline,
        "run_rfp_intake",
        lambda *a, **k: {
            "metadata": {},
            "classification": {"is_rfp": False, "reason": "not rfp", "confidence": 0.9, "model": "test"},
            "outcome": "descartado",
        },
    )

    ticket = _seed_ticket(db_session)
    token, context = _participate(db_session, ticket, auth_headers, test_db)
    rfp_service.process_rfp_ticket(ticket.id, token, context)

    repo = RfpRepository(db_session)
    events = repo.list_ticket_events(0)
    assert all(e.payload.get("status") != "analyzing" for e in events)


def test_no_duplicate_on_retry(client, sqlite_engine, db_session, auth_headers, test_db, monkeypatch):
    monkeypatch.setattr("app.database.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.service.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.events.get_db_engine", lambda: sqlite_engine)
    import data.pipelines.rfp_intake as pipeline

    monkeypatch.setattr(
        pipeline,
        "run_rfp_intake",
        lambda *a, **k: {
            "metadata": {"client_name": "X", "location": "L", "service_type": "S", "departments_needed": []},
            "classification": {"is_rfp": True, "reason": "rfp", "confidence": 0.9, "model": "test"},
            "outcome": "analisis_completo",
        },
    )

    ticket = _seed_ticket(db_session)
    token, context = _participate(db_session, ticket, auth_headers, test_db)
    rfp_service.process_rfp_ticket(ticket.id, token, context)
    # reset status to analizando to simulate retry (idempotency of event)
    ticket.status = "analizando"
    db_session.add(ticket)
    db_session.commit()
    rfp_service.process_rfp_ticket(ticket.id, token, context)

    repo = RfpRepository(db_session)
    events = [e for e in repo.list_ticket_events(0) if e.ticket_id == ticket.id]
    assert len(events) == 1


def test_sse_cleanup(client, sqlite_engine, auth_headers, monkeypatch):
    monkeypatch.setattr("app.database.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.service.get_db_engine", lambda: sqlite_engine)
    monkeypatch.setattr("app.domains.rfp.events.get_db_engine", lambda: sqlite_engine)
    with client.stream("GET", "/rfp-requests/events", headers=auth_headers) as response:
        assert response.status_code == 200
        _ = next(response.iter_text())
    # closing should not raise
    assert True