"""
router.py — Brasaland · User management endpoints

POST   /users          Register a new user (public)
GET    /users          List all users (authenticated)
GET    /users/{id}     Get user by ID (authenticated)
PUT    /users/{id}     Update user (admin or self)
DELETE /users/{id}     Delete user (admin only)
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from app.database import get_db
from app.domains.access.models import Role, UserAssignment
from app.domains.access.policy import AccessContext, require_capability
from app.domains.auth.dependencies import get_current_user

from .schemas import (
    DeleteResponse,
    UserCreate,
    UserListResponse,
    UserRegistrationResponse,
    UserResponse,
    UserUpdate,
)
from . import service

router = APIRouter(prefix="/users", tags=["users"])
admin_access = require_capability(3)


def _assignment_response(user: UserResponse, session: Session) -> UserResponse:
    if not user.uuid:
        return user.model_copy(update={"role": "unassigned"})
    try:
        user_uuid = uuid.UUID(user.uuid)
    except ValueError:
        return user.model_copy(update={"role": "unassigned"})
    assignment = session.exec(
        select(UserAssignment).where(UserAssignment.user_uuid == user_uuid)
    ).one_or_none()
    role = session.get(Role, assignment.role_id) if assignment else None
    if assignment is None or role is None:
        return user.model_copy(update={"role": "unassigned"})
    return user.model_copy(update={
        "role": role.code,
        "role_id": str(assignment.role_id),
        "department_id": str(assignment.department_id),
    })


@router.post("", response_model=UserRegistrationResponse, status_code=201)
def create_user(data: UserCreate, _: AccessContext = Depends(admin_access)) -> UserRegistrationResponse:
    """Create an inactive user pending explicit assignment and activation."""
    user = service.create_user(data)
    return UserRegistrationResponse(
        detail="User created pending assignment and activation",
        id=user.id,
    )


@router.get("", response_model=UserListResponse)
def list_users(
    _: AccessContext = Depends(admin_access),
    session: Session = Depends(get_db),
) -> UserListResponse:
    """List all users. Requires admin role."""
    users = [_assignment_response(user, session) for user in service.get_all_users()]
    return UserListResponse(users=users, total=len(users))


@router.get("/{user_id}", response_model=UserResponse)
def get_user(
    user_id: str,
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> UserResponse:
    """Get the caller's own account or an account managed by an admin."""
    if str(current_user.doc_id) != user_id and (current_user.get("access_rank") or 0) < 3:
        raise HTTPException(status_code=403, detail="Only administrators can view other users")
    user = service.get_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return _assignment_response(user, session)


@router.put("/{user_id}", response_model=UserResponse)
def update_user(
    user_id: str,
    data: UserUpdate,
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> UserResponse:
    """Update user credentials. Only admin or the user themselves."""
    caller_id = str(current_user.doc_id)
    is_admin = (current_user.get("access_rank") or 0) >= 3

    if caller_id != user_id and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own profile unless you are an admin",
        )

    user = service.update_user(user_id, data)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return _assignment_response(user, session)


@router.delete("/{user_id}", response_model=DeleteResponse)
def delete_user(
    user_id: str,
    actor: AccessContext = Depends(admin_access),
    session: Session = Depends(get_db),
) -> DeleteResponse:
    """Delete a user and their linked profile. Admin only."""
    existing = service.get_user_by_id(user_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="User not found")
    if existing.uuid and uuid.UUID(existing.uuid) == actor.user_uuid:
        raise HTTPException(status_code=409, detail="An administrator cannot delete their own account")
    assignment = session.exec(
        select(UserAssignment).where(UserAssignment.user_uuid == uuid.UUID(existing.uuid))
    ).one_or_none() if existing.uuid else None
    if assignment is not None:
        session.delete(assignment)
        session.commit()
    deleted = service.delete_user(user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="User not found")
    return DeleteResponse(detail="User and linked profile deleted")
