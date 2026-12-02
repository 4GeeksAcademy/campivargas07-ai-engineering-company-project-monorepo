"""Resolve a TinyDB account to its unique stable identity."""

import uuid

from fastapi import HTTPException
from tinydb import Query
from tinydb.table import Document

from app import database


def resolve_user(user_id: str) -> tuple[Document, uuid.UUID]:
    try:
        doc_id = int(user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="User not found") from exc
    user = database.users_table.get(doc_id=doc_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    try:
        user_uuid = uuid.UUID(str(user["uuid"]))
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=409, detail="User has no valid stable UUID") from exc
    if len(database.users_table.search(Query().uuid == str(user_uuid))) != 1:
        raise HTTPException(status_code=409, detail="User UUID is not unique")
    return user, user_uuid
