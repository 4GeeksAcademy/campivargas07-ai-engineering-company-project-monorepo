"""
router.py — Brasaland · Inventory HTTP API Endpoints

Prefix: /inventory
Endpoints:
- GET  /inventory/products            List ingredients with calculated stock for mandatory local_id
- POST /inventory/products            Create a new ingredient (authenticated)
- GET  /inventory/products/{id}       Get ingredient by ID with stock for mandatory local_id
- POST /inventory/orders/inbound      Record an inbound order (stock receipt, authenticated)
- POST /inventory/orders/outbound     Record an outbound order (stock consumption, authenticated)
- GET  /inventory/orders              List orders with joined ingredient details (authenticated, no N+1)
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session

from app.database import get_db
from app.domains.access.models import Department
from app.domains.access.policy import (
    AccessContext, allowed_locations, check_capability, require_capability,
    require_department, require_location,
)

from . import service
from .schemas import (
    InboundOrderCreate,
    IngredientCreate,
    IngredientResponse,
    IngredientWithStockResponse,
    OrderListResponse,
    OrderResponse,
    OutboundOrderCreate,
)

router = APIRouter(prefix="/inventory", tags=["inventory"])
read_access = require_capability(1)
admin_access = require_capability(3)


def _department(context: AccessContext, db: Session, requested: uuid.UUID | None) -> uuid.UUID:
    department_id = requested or context.department_id
    require_department(context, department_id)
    if db.get(Department, department_id) is None:
        raise HTTPException(status_code=404, detail="Department not found")
    return department_id


@router.get("/products", response_model=list[IngredientWithStockResponse])
def list_products(
    local_id: str = Query(..., min_length=1, description="Mandatory restaurant location ID (e.g. MED-001)"),
    department_id: uuid.UUID | None = Query(None),
    context: AccessContext = Depends(read_access),
    db: Session = Depends(get_db),
) -> list[IngredientWithStockResponse]:
    """List all ingredients with calculated stock for the requested restaurant."""
    require_location(allowed_locations(context, db), local_id)
    return service.list_products(session=db, local_id=local_id, department_id=_department(context, db, department_id))


@router.post("/products", response_model=IngredientResponse, status_code=status.HTTP_201_CREATED)
def create_product(
    data: IngredientCreate,
    _: AccessContext = Depends(admin_access),
    db: Session = Depends(get_db),
) -> IngredientResponse:
    """Create a new ingredient in the central catalog."""
    return service.create_ingredient(session=db, data=data)


@router.get("/products/{product_id}", response_model=IngredientWithStockResponse)
def get_product(
    product_id: uuid.UUID,
    local_id: str = Query(..., min_length=1, description="Mandatory restaurant location ID (e.g. MED-001)"),
    department_id: uuid.UUID | None = Query(None),
    context: AccessContext = Depends(read_access),
    db: Session = Depends(get_db),
) -> IngredientWithStockResponse:
    """Get an ingredient and its dynamic stock for the requested restaurant."""
    require_location(allowed_locations(context, db), local_id)
    return service.get_product_by_id(session=db, product_id=product_id, local_id=local_id, department_id=_department(context, db, department_id))


@router.post("/orders/inbound", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
def create_inbound_order(
    data: InboundOrderCreate,
    context: AccessContext = Depends(read_access),
    db: Session = Depends(get_db),
) -> OrderResponse:
    """Record an authenticated inbound inventory movement (stock receipt)."""
    require_location(allowed_locations(context, db), data.local_id)
    return service.create_inbound_order(
        session=db, data=data, user_uuid=context.user_uuid, department_id=_department(context, db, data.department_id),
    )


@router.post("/orders/outbound", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
def create_outbound_order(
    data: OutboundOrderCreate,
    context: AccessContext = Depends(read_access),
    db: Session = Depends(get_db),
) -> OrderResponse:
    """
    Record an authenticated outbound inventory movement (stock consumption).
    Validates stock balance under pessimistic row-level lock. Returns 400 if insufficient.
    """
    require_location(allowed_locations(context, db), data.local_id)
    return service.create_outbound_order(
        session=db, data=data, user_uuid=context.user_uuid, department_id=_department(context, db, data.department_id),
    )


@router.get("/orders", response_model=OrderListResponse)
def list_orders(
    local_id: Optional[str] = Query(None, description="Filter by restaurant location"),
    ingredient_id: Optional[uuid.UUID] = Query(None, description="Filter by ingredient ID"),
    order_type: Optional[str] = Query(None, alias="type", description="Filter by 'inbound' or 'outbound'"),
    department_id: uuid.UUID | None = Query(None),
    include_unassigned: bool = Query(False),
    context: AccessContext = Depends(read_access),
    db: Session = Depends(get_db),
) -> OrderListResponse:
    """List inventory orders with joined ingredient details (no N+1 queries)."""
    locations = allowed_locations(context, db)
    if local_id is not None:
        require_location(locations, local_id)
    if include_unassigned:
        check_capability(context, 3)
        if department_id is not None:
            raise HTTPException(status_code=422, detail="Cannot combine department and unassigned filters")
        scope = None
    else:
        scope = _department(context, db, department_id)
    return service.list_orders(
        session=db,
        allowed_local_ids=locations,
        department_id=scope,
        local_id=local_id,
        ingredient_id=ingredient_id,
        order_type=order_type,
    )
