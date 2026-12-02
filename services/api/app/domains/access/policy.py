"""Authorization based on current assignments, never JWT role claims."""

from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, HTTPException, status
from sqlmodel import Session, select

from app.domains.auth.dependencies import get_current_user
from .models import UserLocationGrant


@dataclass(frozen=True)
class AccessContext:
    user_uuid: UUID
    role_id: UUID
    department_id: UUID
    rank: int


def access_context(user: dict = Depends(get_current_user)) -> AccessContext:
    assignment = user.get("access_assignment")
    if assignment is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "assignment_required", "message": "User has no valid assignment"},
        )
    return AccessContext(
        user_uuid=UUID(str(user["uuid"])),
        role_id=assignment.role_id,
        department_id=assignment.department_id,
        rank=user["access_rank"],
    )


def require_capability(minimum_rank: int):
    def check(context: AccessContext = Depends(access_context)) -> AccessContext:
        check_capability(context, minimum_rank)
        return context

    return check


def check_capability(context: AccessContext, minimum_rank: int) -> None:
    if context.rank < minimum_rank:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "insufficient_capability", "message": "Insufficient role capability"},
        )


def require_department(context: AccessContext, department_id: UUID | None) -> None:
    if context.rank < 3 and context.department_id != department_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "out_of_scope", "message": "Department is outside your scope"},
        )


def allowed_locations(context: AccessContext, session: Session) -> list[str]:
    locations = list(session.exec(
        select(UserLocationGrant.local_id).where(UserLocationGrant.user_uuid == context.user_uuid)
    ).all())
    if not locations:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "location_required", "message": "No locations assigned"},
        )
    return locations


def require_location(locations: list[str], local_id: str) -> None:
    if local_id not in locations:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "out_of_scope", "message": "Location is outside your scope"},
        )
