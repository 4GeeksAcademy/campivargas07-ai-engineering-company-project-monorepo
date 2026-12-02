import os
import uuid
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select
from sqlalchemy import event

from app.domains.access.models import Department, InternalReport, Role, UserAssignment
from app.domains.access.seed import seed_access_catalog, seed_demo_data


@pytest.fixture
def session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    SQLModel.metadata.create_all(
        engine,
        tables=[
            Role.__table__,
            Department.__table__,
            UserAssignment.__table__,
            InternalReport.__table__,
        ],
    )
    with Session(engine) as db:
        yield db
    engine.dispose()


def test_assignment_changes_do_not_change_other_axis(session):
    employee = Role(code="employee", name="Employee", rank=1)
    supervisor = Role(code="supervisor", name="Supervisor", rank=2)
    operations = Department(code="restaurant_operations", name="Restaurant Operations")
    marketing = Department(code="marketing", name="Marketing and Digital Experience")
    session.add_all([employee, supervisor, operations, marketing])
    session.commit()

    assignment = UserAssignment(
        user_uuid=uuid.uuid4(), role_id=supervisor.id, department_id=operations.id
    )
    session.add(assignment)
    session.commit()
    assignment.department_id = marketing.id
    session.commit()
    session.refresh(assignment)
    assert assignment.role_id == supervisor.id

    assignment.role_id = employee.id
    session.commit()
    session.refresh(assignment)
    assert assignment.department_id == marketing.id


def test_assignment_rejects_missing_department_and_duplicate_user(session):
    role = Role(code="employee", name="Employee", rank=1)
    department = Department(code="marketing", name="Marketing and Digital Experience")
    session.add_all([role, department])
    session.commit()
    user_uuid = uuid.uuid4()
    session.add(UserAssignment(user_uuid=user_uuid, role_id=role.id, department_id=uuid.uuid4()))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    session.add(UserAssignment(user_uuid=user_uuid, role_id=role.id, department_id=department.id))
    session.commit()
    session.add(UserAssignment(user_uuid=user_uuid, role_id=role.id, department_id=department.id))
    with pytest.raises(IntegrityError):
        session.commit()


def test_report_requires_existing_department(session):
    session.add(
        InternalReport(
            department_id=uuid.uuid4(),
            title="Report",
            body="Body",
            created_by=uuid.uuid4(),
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    assert session.exec(select(InternalReport)).all() == []


def test_catalog_seed_is_idempotent_and_preserves_existing_names(session):
    seed_access_catalog(session)
    session.commit()
    role = session.exec(select(Role).where(Role.code == "employee")).one()
    role.name = "Custom name"
    session.commit()

    seed_access_catalog(session)
    session.commit()
    assert len(session.exec(select(Role)).all()) == 3
    assert len(session.exec(select(Department)).all()) == 6
    assert session.get(Role, role.id).name == "Custom name"


def test_catalog_seed_rejects_mismatched_canonical_rank(session):
    session.add(Role(code="employee", name="Employee", rank=3))
    session.commit()
    with pytest.raises(ValueError, match="unexpected rank"):
        seed_access_catalog(session)


def test_additive_migration_can_be_reapplied_without_changing_assignments(tmp_path):
    migration = Path(__file__).resolve().parents[1] / "migrations" / "001_access.sql"
    with sqlite3.connect(tmp_path / "migration.sqlite") as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(migration.read_text())
        db.execute("INSERT INTO access_role VALUES (?, ?, ?, ?)", ("r1", "employee", "Employee", 1))
        db.execute("INSERT INTO access_department VALUES (?, ?, ?)", ("d1", "marketing", "Marketing"))
        db.execute("INSERT INTO access_user_assignment VALUES (?, ?, ?, ?)", ("a1", "u1", "r1", "d1"))
        db.commit()
        db.executescript(migration.read_text())
        assert db.execute("SELECT user_uuid, role_id, department_id FROM access_user_assignment").fetchall() == [
            ("u1", "r1", "d1")
        ]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO access_user_assignment VALUES (?, ?, ?, ?)", ("a2", "u2", "r1", "missing"))


@pytest.fixture
def postgres_access_session():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    if make_url(url).get_backend_name() != "postgresql":
        pytest.fail("TEST_DATABASE_URL must point to an isolated PostgreSQL database")
    engine = create_engine(url)
    migration = (Path(__file__).resolve().parents[1] / "migrations" / "001_access.sql").read_text()
    schema = f"access_test_{uuid.uuid4().hex}"
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
                connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
                connection.exec_driver_sql(migration)
                with Session(bind=connection) as db:
                    yield db, migration
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


@pytest.mark.postgres
def test_postgres_migration_seed_and_independent_assignment_changes(postgres_access_session):
    session, migration = postgres_access_session
    seed_access_catalog(session)
    seed_access_catalog(session)
    role = session.exec(select(Role).where(Role.code == "supervisor")).one()
    employee = session.exec(select(Role).where(Role.code == "employee")).one()
    operations = session.exec(select(Department).where(Department.code == "restaurant_operations")).one()
    marketing = session.exec(select(Department).where(Department.code == "marketing")).one()
    assignment = UserAssignment(user_uuid=uuid.uuid4(), role_id=role.id, department_id=operations.id)
    session.add(assignment)
    session.flush()
    session.connection().exec_driver_sql(migration)
    assert len(session.exec(select(Role)).all()) == 3
    assert len(session.exec(select(Department)).all()) == 6

    assignment.department_id = marketing.id
    session.flush()
    session.refresh(assignment)
    assert assignment.department_id == marketing.id and assignment.role_id == role.id
    assignment.role_id = employee.id
    session.flush()
    session.refresh(assignment)
    assert assignment.role_id == employee.id and assignment.department_id == marketing.id


@pytest.mark.postgres
def test_postgres_assignment_constraints(postgres_access_session):
    session, _ = postgres_access_session
    seed_access_catalog(session)
    role = session.exec(select(Role).where(Role.code == "employee")).one()
    department = session.exec(select(Department).where(Department.code == "marketing")).one()
    user_uuid = uuid.uuid4()

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(UserAssignment(user_uuid=user_uuid, role_id=role.id, department_id=uuid.uuid4()))
            session.flush()
    session.add(UserAssignment(user_uuid=user_uuid, role_id=role.id, department_id=department.id))
    session.flush()
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(UserAssignment(user_uuid=user_uuid, role_id=role.id, department_id=department.id))
            session.flush()
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(Role(code="invalid-rank", name="Invalid", rank=4))
            session.flush()


@pytest.mark.postgres
def test_postgres_inventory_migration_preserves_unassigned_history(postgres_access_session):
    session, _ = postgres_access_session
    connection = session.connection()
    connection.exec_driver_sql("CREATE TABLE ingredient_entry (id uuid PRIMARY KEY)")
    connection.exec_driver_sql("CREATE TABLE ingredient_exit (id uuid PRIMARY KEY)")
    historical_id = str(uuid.uuid4())
    connection.exec_driver_sql("INSERT INTO ingredient_entry (id) VALUES (%s)", (historical_id,))
    migration = (Path(__file__).resolve().parents[1] / "migrations" / "002_inventory_scope.sql").read_text()
    connection.exec_driver_sql(migration)
    connection.exec_driver_sql(migration)
    row = connection.exec_driver_sql(
        "SELECT department_id FROM ingredient_entry WHERE id = %s", (historical_id,),
    ).one()
    assert row[0] is None
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            connection.exec_driver_sql(
                "UPDATE ingredient_entry SET department_id = %s WHERE id = %s",
                (str(uuid.uuid4()), historical_id),
            )


@pytest.mark.postgres
def test_postgres_rfp_migration_requires_explicit_historical_grants(postgres_access_session):
    session, _ = postgres_access_session
    connection = session.connection()
    connection.exec_driver_sql("CREATE TABLE rfp_ticket (id uuid PRIMARY KEY)")
    connection.exec_driver_sql(
        "CREATE TABLE rfp_department_approver (id uuid PRIMARY KEY, user_uuid text NOT NULL)"
    )
    ticket_id, approver_id = uuid.uuid4(), uuid.uuid4()
    connection.exec_driver_sql("INSERT INTO rfp_ticket (id) VALUES (%s)", (str(ticket_id),))
    connection.exec_driver_sql(
        "INSERT INTO rfp_department_approver (id, user_uuid) VALUES (%s, %s)",
        (str(approver_id), str(uuid.uuid4())),
    )
    migration = (Path(__file__).resolve().parents[1] / "migrations" / "003_rfp_participants.sql").read_text()
    connection.exec_driver_sql(migration)
    connection.exec_driver_sql(migration)
    assert connection.exec_driver_sql("SELECT count(*) FROM rfp_participant").scalar_one() == 0
    assert connection.exec_driver_sql(
        "SELECT access_department_id FROM rfp_department_approver WHERE id = %s",
        (str(approver_id),),
    ).scalar_one() is None


@pytest.mark.postgres
def test_postgres_http_scope_and_current_assignments(postgres_access_session, monkeypatch):
    from app.database import get_db
    from app.main import app

    session, _ = postgres_access_session
    monkeypatch.setenv("BRASALAND_DEMO_SEED", "1")
    seed_demo_data(session, "DemoPassword123")
    session.commit()
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: session)

    with TestClient(app) as client:
        def login(email):
            response = client.post("/auth/login", json={"email": email, "password": "DemoPassword123"})
            assert response.status_code == 200
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        felipe = login("felipe.ops@brasaland.example")
        lucia = login("lucia.procurement@brasaland.example")
        employee = login("camila.marketing@brasaland.example")
        admin = login("nicolas.admin@brasaland.example")
        ops = client.get("/internal-reports", headers=felipe).json()
        compras = client.get("/internal-reports", headers=lucia).json()
        assert [item["title"] for item in ops] == ["Medellín Centro — Friday stockout"]
        assert [item["title"] for item in compras] == ["Carnes del Valle rate change"]
        for headers, report in ((felipe, compras[0]), (lucia, ops[0])):
            response = client.get(f"/internal-reports/{report['id']}", headers=headers)
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "out_of_scope"

        before = client.get("/auth/me", headers=lucia).json()["user"]
        employee_role = session.exec(select(Role).where(Role.code == "employee")).one()
        marketing = session.exec(select(Department).where(Department.code == "marketing")).one()
        assert client.get("/roles", headers=felipe).status_code == 403
        denied = client.patch(
            f"/users/{before['id']}/assignment", headers=felipe,
            json={"department_id": str(marketing.id)},
        )
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == "insufficient_capability"
        report_path = f"/internal-reports/{ops[0]['id']}"
        report_update = {"title": "Changed", "body": "Changed"}
        denied = client.put(report_path, headers=employee, json=report_update)
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == "insufficient_capability"
        assert client.put(report_path, headers=admin, json=report_update).status_code == 200

        response = client.patch(
            f"/users/{before['id']}/assignment", headers=admin,
            json={"department_id": str(marketing.id)},
        )
        assert response.status_code == 200
        after = client.get("/auth/me", headers=lucia).json()["user"]
        assert after["role_id"] == before["role_id"]
        assert after["department_id"] == str(marketing.id)
        assert client.get("/internal-reports", headers=lucia).json() == []
        assert client.get(f"/internal-reports/{compras[0]['id']}", headers=admin).status_code == 200

        before = client.get("/auth/me", headers=felipe).json()["user"]
        response = client.patch(
            f"/users/{before['id']}/assignment", headers=admin,
            json={"role_id": str(employee_role.id)},
        )
        assert response.status_code == 200
        after = client.get("/auth/me", headers=felipe).json()["user"]
        assert after["role_id"] == str(employee_role.id)
        assert after["department_id"] == before["department_id"]
        denied = client.put(report_path, headers=felipe, json=report_update)
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == "insufficient_capability"
