"""Department-scoped reports and access administration."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app import database
from app.database import get_db

from .identity import resolve_user
from .models import Department, InternalReport, Role, UserAssignment, UserLocationGrant
from .policy import AccessContext, require_capability, require_department

router = APIRouter(tags=["access"])
logger = logging.getLogger("brasaland.access")
read_access = require_capability(1)
update_access = require_capability(2)
admin_access = require_capability(3)


class RoleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=150)
    rank: int = Field(ge=1, le=3)


class NameUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=150)


class DepartmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=150)


class AssignmentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    activate: bool = False

    @model_validator(mode="after")
    def validate_changes(self):
        if not ({"role_id", "department_id"} & self.model_fields_set):
            raise ValueError("Provide role_id and/or department_id")
        if any(getattr(self, field) is None for field in {"role_id", "department_id"} & self.model_fields_set):
            raise ValueError("Assignment fields cannot be null")
        return self


class LocationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    locations: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]] = Field(max_length=100)

    @model_validator(mode="after")
    def validate_unique_locations(self):
        if len(set(self.locations)) != len(self.locations):
            raise ValueError("Locations must be unique")
        return self


class ReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    department_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=255)
    body: str = Field(min_length=1)


class ReportUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=255)
    body: str = Field(min_length=1)


class ReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    department_id: uuid.UUID
    title: str
    body: str
    created_by: uuid.UUID
    created_at: datetime


def _get_or_404(session: Session, model, item_id: uuid.UUID):
    item = session.get(model, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Record not found")
    return item


def _commit(session: Session) -> None:
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="Conflicting record") from exc


@router.get("/roles", response_model=list[Role])
def list_roles(_: AccessContext = Depends(admin_access), session: Session = Depends(get_db)):
    return session.exec(select(Role).order_by(Role.rank, Role.code)).all()


@router.post("/roles", response_model=Role, status_code=201)
def create_role(data: RoleCreate, _: AccessContext = Depends(admin_access), session: Session = Depends(get_db)):
    item = Role(**data.model_dump())
    session.add(item)
    _commit(session)
    session.refresh(item)
    return item


@router.get("/roles/{role_id}", response_model=Role)
def get_role(role_id: uuid.UUID, _: AccessContext = Depends(admin_access), session: Session = Depends(get_db)):
    return _get_or_404(session, Role, role_id)


@router.put("/roles/{role_id}", response_model=Role)
def update_role(role_id: uuid.UUID, data: NameUpdate, _: AccessContext = Depends(admin_access), session: Session = Depends(get_db)):
    item = _get_or_404(session, Role, role_id)
    item.name = data.name
    session.add(item)
    _commit(session)
    session.refresh(item)
    return item


@router.get("/departments", response_model=list[Department])
def list_departments(_: AccessContext = Depends(admin_access), session: Session = Depends(get_db)):
    return session.exec(select(Department).order_by(Department.code)).all()


@router.post("/departments", response_model=Department, status_code=201)
def create_department(data: DepartmentCreate, _: AccessContext = Depends(admin_access), session: Session = Depends(get_db)):
    item = Department(**data.model_dump())
    session.add(item)
    _commit(session)
    session.refresh(item)
    return item


@router.get("/departments/{department_id}", response_model=Department)
def get_department(department_id: uuid.UUID, _: AccessContext = Depends(admin_access), session: Session = Depends(get_db)):
    return _get_or_404(session, Department, department_id)


@router.put("/departments/{department_id}", response_model=Department)
def update_department(department_id: uuid.UUID, data: NameUpdate, _: AccessContext = Depends(admin_access), session: Session = Depends(get_db)):
    item = _get_or_404(session, Department, department_id)
    item.name = data.name
    session.add(item)
    _commit(session)
    session.refresh(item)
    return item


@router.patch("/users/{user_id}/assignment")
def update_assignment(
    user_id: str,
    data: AssignmentUpdate,
    actor: AccessContext = Depends(admin_access),
    session: Session = Depends(get_db),
):
    user, user_uuid = resolve_user(user_id)

    assignment = session.exec(
        select(UserAssignment).where(UserAssignment.user_uuid == user_uuid).with_for_update()
    ).one_or_none()
    if assignment is None:
        if data.role_id is None or data.department_id is None:
            raise HTTPException(status_code=422, detail="Both fields are required for an initial assignment")
        assignment = UserAssignment(user_uuid=user_uuid, role_id=data.role_id, department_id=data.department_id)
    if data.role_id is not None:
        role = _get_or_404(session, Role, data.role_id)
        if actor.user_uuid == user_uuid and role.rank < 3:
            raise HTTPException(status_code=409, detail="An administrator cannot demote their own account")
        assignment.role_id = role.id
    if data.department_id is not None:
        department = _get_or_404(session, Department, data.department_id)
        assignment.department_id = department.id
    session.add(assignment)
    _commit(session)
    if data.activate:
        database.users_table.update({"is_active": True}, doc_ids=[user.doc_id])
    logger.info("assignment_changed actor=%s user=%s", actor.user_uuid, user_uuid)
    return {
        "user_id": user_id,
        "role_id": assignment.role_id,
        "department_id": assignment.department_id,
        "is_active": bool(data.activate or user.get("is_active", False)),
    }


@router.get("/users/{user_id}/locations", response_model=list[str])
def list_user_locations(
    user_id: str, _: AccessContext = Depends(admin_access), session: Session = Depends(get_db),
):
    _, user_uuid = resolve_user(user_id)
    return list(session.exec(
        select(UserLocationGrant.local_id)
        .where(UserLocationGrant.user_uuid == user_uuid)
        .order_by(UserLocationGrant.local_id)
    ).all())


@router.put("/users/{user_id}/locations", response_model=list[str])
def update_user_locations(
    user_id: str, data: LocationUpdate, actor: AccessContext = Depends(admin_access),
    session: Session = Depends(get_db),
):
    _, user_uuid = resolve_user(user_id)
    assignment = session.exec(
        select(UserAssignment).where(UserAssignment.user_uuid == user_uuid).with_for_update()
    ).one_or_none()
    if assignment is None:
        raise HTTPException(status_code=409, detail="User must have a role and department first")
    existing = session.exec(
        select(UserLocationGrant).where(UserLocationGrant.user_uuid == user_uuid)
    ).all()
    for grant in existing:
        session.delete(grant)
    session.flush()
    session.add_all(UserLocationGrant(user_uuid=user_uuid, local_id=local_id) for local_id in data.locations)
    _commit(session)
    logger.info("locations_changed actor=%s user=%s", actor.user_uuid, user_uuid)
    return sorted(data.locations)


@router.get("/internal-reports", response_model=list[ReportResponse])
def list_reports(context: AccessContext = Depends(read_access), session: Session = Depends(get_db)):
    statement = select(InternalReport)
    if context.rank < 3:
        statement = statement.where(InternalReport.department_id == context.department_id)
    return session.exec(statement.order_by(InternalReport.created_at)).all()


@router.post("/internal-reports", response_model=ReportResponse, status_code=status.HTTP_201_CREATED)
def create_report(data: ReportCreate, context: AccessContext = Depends(read_access), session: Session = Depends(get_db)):
    department_id = data.department_id or context.department_id
    require_department(context, department_id)
    _get_or_404(session, Department, department_id)
    item = InternalReport(
        department_id=department_id, title=data.title, body=data.body, created_by=context.user_uuid
    )
    session.add(item)
    _commit(session)
    session.refresh(item)
    return item


def _report(session: Session, report_id: uuid.UUID, context: AccessContext) -> InternalReport:
    item = _get_or_404(session, InternalReport, report_id)
    require_department(context, item.department_id)
    return item


@router.get("/internal-reports/{report_id}", response_model=ReportResponse)
def get_report(report_id: uuid.UUID, context: AccessContext = Depends(read_access), session: Session = Depends(get_db)):
    return _report(session, report_id, context)


@router.put("/internal-reports/{report_id}", response_model=ReportResponse)
def update_report(report_id: uuid.UUID, data: ReportUpdate, context: AccessContext = Depends(update_access), session: Session = Depends(get_db)):
    item = _report(session, report_id, context)
    item.title, item.body = data.title, data.body
    session.add(item)
    _commit(session)
    session.refresh(item)
    return item


@router.delete("/internal-reports/{report_id}", status_code=204)
def delete_report(report_id: uuid.UUID, context: AccessContext = Depends(admin_access), session: Session = Depends(get_db)):
    item = _report(session, report_id, context)
    session.delete(item)
    _commit(session)
