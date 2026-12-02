"""Persistent role, department, assignment, and internal report records."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Column, DateTime, String, UniqueConstraint
from sqlmodel import Field, SQLModel


class Role(SQLModel, table=True):
    __tablename__ = "access_role"
    __table_args__ = (
        CheckConstraint("rank BETWEEN 1 AND 3", name="ck_access_role_rank"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    code: str = Field(sa_column=Column(String(64), nullable=False, unique=True))
    name: str = Field(sa_column=Column(String(150), nullable=False))
    rank: int = Field(nullable=False)


class Department(SQLModel, table=True):
    __tablename__ = "access_department"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    code: str = Field(sa_column=Column(String(64), nullable=False, unique=True))
    name: str = Field(sa_column=Column(String(150), nullable=False))


class UserAssignment(SQLModel, table=True):
    __tablename__ = "access_user_assignment"
    __table_args__ = (
        UniqueConstraint("user_uuid", name="uq_access_assignment_user"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_uuid: uuid.UUID = Field(nullable=False, index=True)
    role_id: uuid.UUID = Field(foreign_key="access_role.id", nullable=False)
    department_id: uuid.UUID = Field(foreign_key="access_department.id", nullable=False)


class UserLocationGrant(SQLModel, table=True):
    __tablename__ = "access_user_location"
    __table_args__ = (
        UniqueConstraint("user_uuid", "local_id", name="uq_access_user_location"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_uuid: uuid.UUID = Field(nullable=False, index=True)
    local_id: str = Field(sa_column=Column(String(50), nullable=False))


class InternalReport(SQLModel, table=True):
    __tablename__ = "access_internal_report"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    department_id: uuid.UUID = Field(
        foreign_key="access_department.id", nullable=False, index=True
    )
    title: str = Field(sa_column=Column(String(255), nullable=False))
    body: str = Field(nullable=False)
    created_by: uuid.UUID = Field(nullable=False, index=True)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    seed_key: str | None = Field(
        default=None, sa_column=Column(String(100), nullable=True, unique=True)
    )
