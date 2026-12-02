"""Canonical and explicitly opted-in development seeds."""

import os
import uuid
from datetime import datetime, timezone

from tinydb import Query
from sqlmodel import Session, select

from app import database
from app.domains.auth.service import hash_password, validate_password_policy

from .models import Department, InternalReport, Role, UserAssignment

ROLES_SEED = (
    ("employee", "Employee", 1),
    ("supervisor", "Supervisor", 2),
    ("admin", "Admin", 3),
)

DEPARTMENTS_SEED = (
    ("restaurant_operations", "Restaurant Operations"),
    ("procurement", "Procurement and Suppliers"),
    ("marketing", "Marketing and Digital Experience"),
    ("people_culture", "People and Culture"),
    ("training_quality", "Training and Quality Standards"),
    ("technology", "Technology"),
)

USERS_SEED = (
    ("felipe.ops@brasaland.example", "Felipe Guerrero", "supervisor", "restaurant_operations"),
    ("lucia.procurement@brasaland.example", "Lucía Fernández", "supervisor", "procurement"),
    ("camila.marketing@brasaland.example", "Camila Ospina", "employee", "marketing"),
    ("jake.training@brasaland.example", "Jake Morrison", "employee", "training_quality"),
    ("nicolas.admin@brasaland.example", "Nicolás Park", "admin", "technology"),
)

REPORTS_SEED = (
    (
        "operations_stockout",
        "restaurant_operations",
        "felipe.ops@brasaland.example",
        "Medellín Centro — Friday stockout",
        "Ribeye 86% depleted before close. Shift report attached.",
    ),
    (
        "procurement_rate_change",
        "procurement",
        "lucia.procurement@brasaland.example",
        "Carnes del Valle rate change",
        "Supplier proposed +8% on beef for Q4. Pending Lucía approval.",
    ),
)


def seed_access_catalog(session: Session) -> None:
    """Insert missing canonical entries without changing existing assignments."""
    for code, name, rank in ROLES_SEED:
        existing = session.exec(select(Role).where(Role.code == code)).one_or_none()
        if existing is None:
            session.add(Role(code=code, name=name, rank=rank))
        elif existing.rank != rank:
            raise ValueError(f"Role {code!r} has an unexpected rank")

    for code, name in DEPARTMENTS_SEED:
        existing = session.exec(
            select(Department).where(Department.code == code)
        ).one_or_none()
        if existing is None:
            session.add(Department(code=code, name=name))

    session.flush()


def seed_demo_data(session: Session, password: str) -> None:
    """Seed demo identities only with an explicit development opt-in."""
    if os.environ.get("BRASALAND_ENV", "").lower() not in {"dev", "development", "local", "test"}:
        raise RuntimeError("Demo seeds require a development or test environment")
    if os.environ.get("BRASALAND_DEMO_SEED") != "1":
        raise RuntimeError("Set BRASALAND_DEMO_SEED=1 to enable demo seeds")
    validate_password_policy(password)
    seed_access_catalog(session)
    query = Query()
    user_ids: dict[str, uuid.UUID] = {}

    for email, name, role_code, department_code in USERS_SEED:
        existing = database.users_table.search(query.email == email)
        if len(existing) > 1:
            raise RuntimeError(f"Duplicate demo email: {email}")
        if existing:
            user = existing[0]
            if user.get("access_demo_seed") != email:
                raise RuntimeError(f"Existing account requires manual review: {email}")
        else:
            user_uuid = str(uuid.uuid4())
            doc_id = database.users_table.insert({
                "uuid": user_uuid,
                "email": email,
                "hashed_password": hash_password(password),
                "role": "user",
                "is_active": True,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "access_demo_seed": email,
            })
            database.users_table.update({"doc_id": doc_id}, doc_ids=[doc_id])
            user = database.users_table.get(doc_id=doc_id)
        if database.profiles_table.get(query.user_id == str(user.doc_id)) is None:
            database.profiles_table.insert({
                "user_id": str(user.doc_id), "name": name, "phone": None, "address": None
            })
        user_uuid = uuid.UUID(str(user["uuid"]))
        if len(database.users_table.search(query.uuid == str(user_uuid))) != 1:
            raise RuntimeError(f"Duplicate user UUID for {email}")
        user_ids[email] = user_uuid
        role = session.exec(select(Role).where(Role.code == role_code)).one()
        department = session.exec(select(Department).where(Department.code == department_code)).one()
        assignment = session.exec(
            select(UserAssignment).where(UserAssignment.user_uuid == user_uuid)
        ).one_or_none()
        if assignment is None:
            session.add(UserAssignment(user_uuid=user_uuid, role_id=role.id, department_id=department.id))
        elif assignment.role_id != role.id or assignment.department_id != department.id:
            raise RuntimeError(f"Existing demo assignment requires manual review: {email}")
        session.flush()

    for key, department_code, email, title, body in REPORTS_SEED:
        existing = session.exec(
            select(InternalReport).where(InternalReport.seed_key == key)
        ).one_or_none()
        if existing is None:
            department = session.exec(
                select(Department).where(Department.code == department_code)
            ).one()
            session.add(InternalReport(
                department_id=department.id, title=title, body=body,
                created_by=user_ids[email], seed_key=key,
            ))
        else:
            department = session.exec(
                select(Department).where(Department.code == department_code)
            ).one()
            if existing.department_id != department.id or existing.created_by != user_ids[email]:
                raise RuntimeError(f"Existing demo report requires manual review: {key}")
    session.flush()
