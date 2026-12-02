"""Revalidate the initiating user before RFP job reads and commits."""

import asyncio
import logging
import uuid
from functools import wraps
from collections.abc import Callable

from fastapi import HTTPException
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from app.domains.access.models import Role, UserAssignment
from app.domains.access.policy import AccessContext, access_context
from app.domains.auth.dependencies import get_current_user
from app.domains.rfp.models import RfpParticipant

logger = logging.getLogger(__name__)
class RfpJobRevoked(Exception):
    """The initiating user no longer has the same access to the ticket."""


def report_revoked_job(
    function: Callable[[uuid.UUID, str, AccessContext], None]
) -> Callable[[uuid.UUID, str, AccessContext], None]:
    @wraps(function)
    def run(ticket_id: uuid.UUID, token: str, context: AccessContext) -> None:
        try:
            function(ticket_id, token, context)
        except RfpJobRevoked:
            logger.warning("RFP job stopped because access was revoked for ticket %s", ticket_id)

    return run


class RfpJobSession(Session):
    def __init__(
        self, engine: Engine, token: str, context: AccessContext, ticket_id: uuid.UUID, minimum_rank: int
    ) -> None:
        super().__init__(engine)
        self.token = token
        self.context = context
        self.ticket_id = ticket_id
        self.minimum_rank = minimum_rank

    def authorize(self, *, lock: bool = False) -> None:
        with self.no_autoflush:
            assignment_query = select(UserAssignment).where(
                UserAssignment.user_uuid == self.context.user_uuid
            )
            participant_query = select(RfpParticipant).where(
                RfpParticipant.ticket_id == self.ticket_id,
                RfpParticipant.user_uuid == self.context.user_uuid,
                RfpParticipant.department_id == self.context.department_id,
            )
            role_query = select(Role).where(Role.id == self.context.role_id)
            if lock:
                assignment_query = assignment_query.with_for_update()
                participant_query = participant_query.with_for_update()
                role_query = role_query.with_for_update()
            assignment = self.exec(assignment_query.execution_options(populate_existing=True)).first()
            role = self.exec(role_query.execution_options(populate_existing=True)).first()
            participant = self.exec(participant_query.execution_options(populate_existing=True)).first()
            if assignment is None or role is None or participant is None:
                raise RfpJobRevoked()
            try:
                user = asyncio.run(get_current_user(self.token, self))
                context = access_context(user)
            except HTTPException as exc:
                raise RfpJobRevoked() from exc
            if context != self.context or context.rank < self.minimum_rank:
                raise RfpJobRevoked()

    def commit(self) -> None:
        self.authorize(lock=True)
        super().commit()
