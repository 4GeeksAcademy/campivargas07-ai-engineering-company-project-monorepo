"""
conftest.py — Global fixtures for Brasaland API tests

Provides:
- Isolated temporary TinyDB database for every test.
- Patches all domain modules using TinyDB tables.
- In-memory SQLite database with foreign keys enabled for fast unit testing.
- Dependency overrides for get_db.
- Reusable test user and authentication fixtures.
- Optional PostgreSQL test engine fixture via TEST_DATABASE_URL.
"""

from __future__ import annotations

import os
if not os.environ.get("SECRET_KEY"):
    os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
if not os.environ.get("PASSWORD_RESET_SECRET_KEY"):
    os.environ["PASSWORD_RESET_SECRET_KEY"] = "test-reset-secret-key-not-for-production"
if not os.environ.get("BRASALAND_ENV"):
    os.environ["BRASALAND_ENV"] = "test"
import uuid
from pathlib import Path
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel
from tinydb import TinyDB

import app.database as database
import app.domains.auth.dependencies as auth_deps
import app.domains.auth.router as auth_router
import app.domains.auth.service as auth_service
import app.domains.procurement.suppliers.confirmation as suppliers_confirmation
import app.domains.procurement.suppliers.service as suppliers_service
import app.domains.agent.memory as agent_memory
import app.domains.chat.repository as chat_repository
import app.domains.profiles.service as profiles_service
import app.domains.users.service as users_service
from app.database import get_db, init_db
from app.main import app


# --- TinyDB Isolation ---
@pytest.fixture(autouse=True)
def test_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[TinyDB, None, None]:
    """Creates a temporary isolated TinyDB database for every test."""
    # A developer's root .env may point at a real PostgreSQL instance. Tests use
    # the SQLite fixture below and must never connect to that external database.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # Security defaults: tests always run with explicit non-default secrets.
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-not-for-production")
    monkeypatch.setenv("PASSWORD_RESET_SECRET_KEY", "test-reset-secret-key-not-for-production")
    monkeypatch.setenv("BRASALAND_ENV", "test")

    db_file = tmp_path / "isolated_test_db.json"
    isolated_db = TinyDB(db_file)

    users_tbl = isolated_db.table("users")
    profiles_tbl = isolated_db.table("profiles")
    password_resets_tbl = isolated_db.table("password_resets")
    suppliers_tbl = isolated_db.table("suppliers")
    supplier_confirmations_tbl = isolated_db.table("supplier_confirmations")
    agent_memories_tbl = isolated_db.table("agent_memories")
    agent_proposals_tbl = isolated_db.table("agent_proposals")
    agent_audits_tbl = isolated_db.table("agent_audits")
    agent_conversations_tbl = isolated_db.table("agent_conversations")
    chat_sessions_tbl = isolated_db.table("chat_sessions")
    chat_messages_tbl = isolated_db.table("chat_messages")

    # Patch database module
    monkeypatch.setattr(database, "db", isolated_db)
    monkeypatch.setattr(database, "users_table", users_tbl)
    monkeypatch.setattr(database, "profiles_table", profiles_tbl)
    monkeypatch.setattr(database, "password_resets_table", password_resets_tbl)
    monkeypatch.setattr(database, "suppliers_table", suppliers_tbl)

    # Patch domain modules that directly imported tables
    monkeypatch.setattr(auth_router, "users_table", users_tbl)
    monkeypatch.setattr(auth_router, "profiles_table", profiles_tbl)
    monkeypatch.setattr(auth_router, "password_resets_table", password_resets_tbl)
    monkeypatch.setattr(auth_deps, "users_table", users_tbl)
    monkeypatch.setattr(users_service, "users_table", users_tbl)
    monkeypatch.setattr(users_service, "profiles_table", profiles_tbl)
    monkeypatch.setattr(profiles_service, "profiles_table", profiles_tbl)
    monkeypatch.setattr(suppliers_service, "suppliers_table", suppliers_tbl)
    monkeypatch.setattr(suppliers_confirmation, "confirmations_table", supplier_confirmations_tbl)
    monkeypatch.setattr(agent_memory, "memories_table", agent_memories_tbl)
    monkeypatch.setattr(agent_memory, "proposals_table", agent_proposals_tbl)
    monkeypatch.setattr(agent_memory, "audits_table", agent_audits_tbl)
    monkeypatch.setattr(agent_memory, "conversations_table", agent_conversations_tbl)
    monkeypatch.setattr(chat_repository, "sessions_table", chat_sessions_tbl)
    monkeypatch.setattr(chat_repository, "messages_table", chat_messages_tbl)

    yield isolated_db
    isolated_db.close()


# --- Fast SQLite Database for Unit Tests ---
@pytest.fixture
def sqlite_engine():
    """In-memory SQLite engine with PRAGMA foreign_keys=ON and StaticPool."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    init_db(bind_engine=engine)
    yield engine
    SQLModel.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def db_session(sqlite_engine) -> Generator[Session, None, None]:
    """Session for the isolated SQLite engine."""
    with Session(sqlite_engine) as session:
        yield session


# --- Reusable Test User & Auth Headers ---
@pytest.fixture
def create_test_user(test_db: TinyDB):
    """Helper fixture to insert an authenticated user into the isolated TinyDB."""
    def _create(
        email: str = "usuario.prueba@brasaland.com",
        password: str = "password123",
        role: str = "user",
        is_active: bool = True,
        name: str | None = "Usuario Prueba",
        phone: str | None = "+57 300 123 4567",
        address: str | None = "Calle 100 # 15-20, Bogotá",
        user_uuid: str | None = None,
    ) -> dict:
        users_tbl = test_db.table("users")
        profiles_tbl = test_db.table("profiles")

        hashed = auth_service.hash_password(password)
        assigned_uuid = user_uuid or str(uuid.uuid4())
        user_doc = {
            "uuid": assigned_uuid,
            "email": email,
            "hashed_password": hashed,
            "role": role,
            "is_active": is_active,
            "created_at": "2026-08-01T12:00:00+00:00",
        }
        doc_id = users_tbl.insert(user_doc)
        users_tbl.update({"doc_id": doc_id}, doc_ids=[doc_id])

        if any(v is not None for v in (name, phone, address)):
            profile_doc = {
                "user_id": str(doc_id),
                "name": name,
                "phone": phone,
                "address": address,
            }
            prof_id = profiles_tbl.insert(profile_doc)
            profiles_tbl.update({"doc_id": prof_id}, doc_ids=[prof_id])

        return users_tbl.get(doc_id=doc_id)

    return _create


@pytest.fixture
def auth_headers(create_test_user, db_session):
    """Provides Bearer authorization for an assigned employee."""
    from app.domains.access.models import Department, Role, UserAssignment

    user = create_test_user()
    role = Role(code="employee", name="Employee", rank=1)
    department = Department(code="operations", name="Operations")
    db_session.add_all([role, department])
    db_session.commit()
    db_session.add(UserAssignment(
        user_uuid=uuid.UUID(user["uuid"]), role_id=role.id, department_id=department.id,
    ))
    db_session.commit()
    token = auth_service.create_access_token(
        data={"sub": str(user.doc_id), "role": user["role"]}
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def assigned_admin_headers(create_test_user, db_session):
    from app.domains.access.models import Department, Role, UserAssignment

    user = create_test_user()
    role = Role(code="admin", name="Admin", rank=3)
    department = Department(code="procurement", name="Procurement and Suppliers")
    db_session.add_all([role, department])
    db_session.commit()
    db_session.add(UserAssignment(
        user_uuid=uuid.UUID(user["uuid"]), role_id=role.id, department_id=department.id,
    ))
    db_session.commit()
    token = auth_service.create_access_token(data={"sub": str(user.doc_id)})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(sqlite_engine) -> Generator[TestClient, None, None]:
    """FastAPI TestClient with get_db overridden to use the isolated SQLite DB."""
    def _override_get_db():
        with Session(sqlite_engine) as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    from app.domains.chat.router import _websocket_engine

    app.dependency_overrides[_websocket_engine] = lambda: sqlite_engine
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
