"""Isolated authorization checks for RFP jobs without loading RFP pipelines."""

import sys
import types
import uuid
from datetime import timedelta

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select
from tinydb import TinyDB
from tinydb.storages import MemoryStorage

from app.domains.access.models import Department, Role, UserAssignment
from app.domains.access.policy import AccessContext
from app.domains.auth import dependencies
from app.domains.auth.service import create_access_token
from app.domains.rfp import service
from app.domains.rfp.job_access import RfpJobRevoked, RfpJobSession
from app.domains.rfp.models import RfpMetadata, RfpParticipant, RfpTicket


@pytest.fixture
def job(monkeypatch):
    database = TinyDB(storage=MemoryStorage)
    users = database.table("users")
    monkeypatch.setattr(dependencies, "users_table", users)
    user_uuid = uuid.uuid4()
    user_id = users.insert({"uuid": str(user_uuid), "is_active": True})
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for table in (
        Role.__table__, Department.__table__, UserAssignment.__table__,
        RfpTicket.__table__, RfpParticipant.__table__, RfpMetadata.__table__,
    ):
        table.create(engine)

    with Session(engine) as db:
        role = Role(code="supervisor", name="Supervisor", rank=2)
        department = Department(code="operations", name="Operations")
        db.add_all([role, department])
        db.commit()
        assignment = UserAssignment(user_uuid=user_uuid, role_id=role.id, department_id=department.id)
        ticket = RfpTicket(
            status="analizando", original_filename="test.pdf", storage_path="/unused/test.pdf",
            idempotency_key=str(uuid.uuid4()),
        )
        db.add_all([assignment, ticket])
        db.commit()
        db.add(RfpParticipant(ticket_id=ticket.id, user_uuid=user_uuid, department_id=department.id))
        db.commit()
        context = AccessContext(user_uuid, role.id, department.id, 2)
        ticket_id = ticket.id
    token = create_access_token(data={"sub": str(user_id)})
    yield engine, users, user_id, ticket_id, context, token
    engine.dispose()
    database.close()


@pytest.mark.parametrize("change", ["department", "role", "participant", "inactive"])
def test_job_refuses_commit_after_access_changes(job, change):
    engine, users, user_id, ticket_id, context, token = job
    with RfpJobSession(engine, token, context, ticket_id, 2) as session:
        session.authorize()
        session.rollback()
        ticket = session.get(RfpTicket, ticket_id)
        with Session(engine) as other:
            assignment = other.exec(
                select(UserAssignment).where(UserAssignment.user_uuid == context.user_uuid)
            ).one()
            if change == "department":
                department = Department(code="marketing", name="Marketing")
                other.add(department)
                other.commit()
                assignment.department_id = department.id
                other.add(assignment)
            elif change == "role":
                role = Role(code="employee", name="Employee", rank=1)
                other.add(role)
                other.commit()
                assignment.role_id = role.id
                other.add(assignment)
            elif change == "participant":
                participant = other.exec(
                    select(RfpParticipant).where(RfpParticipant.ticket_id == ticket_id)
                ).one()
                other.delete(participant)
            else:
                users.update({"is_active": False}, doc_ids=[user_id])
            other.commit()
        ticket.status = "descartado"
        with pytest.raises(RfpJobRevoked):
            session.commit()
        session.rollback()
    with Session(engine) as db:
        assert db.get(RfpTicket, ticket_id).status == "analizando"


@pytest.mark.parametrize("expired", [False, True])
def test_job_rejects_invalid_or_expired_token(job, expired):
    engine, _, user_id, ticket_id, context, _ = job
    token = (
        create_access_token({"sub": str(user_id)}, expires_delta=timedelta(seconds=-1))
        if expired
        else "invalid"
    )
    with RfpJobSession(engine, token, context, ticket_id, 2) as session:
        with pytest.raises(RfpJobRevoked):
            session.authorize()


def install_pipeline(monkeypatch, run):
    pipeline_package = types.ModuleType("data.pipelines")
    pipeline_package.__path__ = []
    pipeline = types.ModuleType("data.pipelines.rfp_intake")
    pipeline.run_rfp_intake = run
    monkeypatch.setitem(sys.modules, "data.pipelines", pipeline_package)
    monkeypatch.setitem(sys.modules, "data.pipelines.rfp_intake", pipeline)


def test_intake_saves_result_when_access_remains_valid(job, monkeypatch):
    engine, _, _, ticket_id, context, token = job
    monkeypatch.setattr(service, "get_db_engine", lambda: engine)
    install_pipeline(monkeypatch, lambda *args, **kwargs: {
        "metadata": {"client_name": "allowed"}, "outcome": "descartado"
    })
    service.process_rfp_ticket(ticket_id, token, context)
    with Session(engine) as db:
        assert db.get(RfpTicket, ticket_id).status == "descartado"
        assert db.exec(select(RfpMetadata).where(RfpMetadata.ticket_id == ticket_id)).one()


def test_intake_does_not_save_pipeline_result_after_revocation(job, monkeypatch, caplog):
    engine, _, _, ticket_id, context, token = job
    monkeypatch.setattr(service, "get_db_engine", lambda: engine)

    def run(*args, **kwargs):
        with Session(engine) as db:
            participant = db.exec(
                select(RfpParticipant).where(RfpParticipant.ticket_id == ticket_id)
            ).one()
            db.delete(participant)
            db.commit()
        return {"metadata": {"client_name": "restricted"}}

    install_pipeline(monkeypatch, run)
    service.process_rfp_ticket(ticket_id, token, context)
    with Session(engine) as db:
        assert db.exec(select(RfpMetadata).where(RfpMetadata.ticket_id == ticket_id)).first() is None
    assert "access was revoked" in caplog.text
