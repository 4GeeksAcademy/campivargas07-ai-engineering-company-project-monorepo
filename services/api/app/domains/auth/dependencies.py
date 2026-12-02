"""
dependencies.py — Brasaland · FastAPI dependency for current user authentication
"""

from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlmodel import Session, select
from tinydb import Query

from app.database import get_db, users_table
from app.domains.access.models import Department, Role, UserAssignment

from .service import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


async def get_current_user(
    token: str = Depends(oauth2_scheme), session: Session = Depends(get_db)
) -> dict:
    """
    Dependency that:
    1. Extracts the Bearer token from the Authorization header.
    2. Decodes and validates the JWT.
    3. Looks up the user in TinyDB by the 'sub' claim (user doc_id).
    4. Ensures the user document contains a stable 'uuid'.
    5. Returns the user document or raises 401/403.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    payload = decode_access_token(token)
    if payload is None:
        raise credentials_exception

    user_id: str | None = payload.get("sub")
    if user_id is None:
        raise credentials_exception

    try:
        user_doc = users_table.get(doc_id=int(user_id))
    except (ValueError, TypeError):
        raise credentials_exception

    if user_doc is None:
        raise credentials_exception

    if not user_doc.get("is_active", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user account",
        )

    # Defensive fallback for existing/fixture records without uuid
    if "uuid" not in user_doc:
        stable_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"brasaland-user-{user_doc.doc_id}"))
        users_table.update({"uuid": stable_uuid}, doc_ids=[user_doc.doc_id])
        user_doc["uuid"] = stable_uuid

    try:
        user_uuid = uuid.UUID(str(user_doc["uuid"]))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=403, detail="Invalid user identity")
    if len(users_table.search(Query().uuid == str(user_uuid))) != 1:
        raise HTTPException(status_code=403, detail="User identity is not unique")

    assignment = session.exec(
        select(UserAssignment).where(UserAssignment.user_uuid == user_uuid)
    ).one_or_none()
    role = session.get(Role, assignment.role_id) if assignment else None
    department = session.get(Department, assignment.department_id) if assignment else None
    if assignment and (role is None or department is None):
        raise HTTPException(status_code=403, detail="Invalid user assignment")
    user_doc["role"] = role.code if role else "unassigned"
    user_doc["access_assignment"] = assignment
    user_doc["access_role"] = role
    user_doc["access_department"] = department
    user_doc["access_rank"] = role.rank if role else None
    return user_doc
