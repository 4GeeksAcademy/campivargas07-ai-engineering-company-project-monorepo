import pytest
import uuid
from decimal import Decimal
from pathlib import Path
from uuid import UUID
from sqlmodel import Session, select

from app.domains.access.models import Department, InternalReport, Role, UserAssignment
from app.domains.access.seed import seed_demo_data
from app.domains.incidents.persistence import IncidentRepository
from app.domains.incidents.router import _get_service
from app.domains.incidents.service import IncidentService
from app.domains.operations.inventory.models import IngredientEntry
from app.domains.procurement.suppliers.schemas import SupplierCreate
from app.domains.procurement.suppliers.service import create_supplier
from app.main import app


@pytest.fixture
def demo(client, sqlite_engine, monkeypatch):
    monkeypatch.setenv("BRASALAND_DEMO_SEED", "1")
    with Session(sqlite_engine) as session:
        seed_demo_data(session, "DemoPassword123")
        session.commit()
        seed_demo_data(session, "DifferentPassword123")
        session.commit()
        assert len(session.exec(select(InternalReport)).all()) == 2
        role = session.exec(select(Role).where(Role.code == "employee")).one()
        marketing = session.exec(select(Department).where(Department.code == "marketing")).one()
        role_id, marketing_id = str(role.id), str(marketing.id)

    def login(email):
        response = client.post("/auth/login", json={"email": email, "password": "DemoPassword123"})
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return {
        "felipe": login("felipe.ops@brasaland.example"),
        "lucia": login("lucia.procurement@brasaland.example"),
        "employee": login("camila.marketing@brasaland.example"),
        "admin": login("nicolas.admin@brasaland.example"),
        "employee_role_id": role_id,
        "marketing_id": marketing_id,
    }


def test_report_scope_and_role_checks(client, demo):
    felipe = client.get("/internal-reports", headers=demo["felipe"])
    lucia = client.get("/internal-reports", headers=demo["lucia"])
    assert felipe.status_code == lucia.status_code == 200
    assert [r["title"] for r in felipe.json()] == ["Medellín Centro — Friday stockout"]
    assert [r["title"] for r in lucia.json()] == ["Carnes del Valle rate change"]
    ops_id, procurement_id = felipe.json()[0]["id"], lucia.json()[0]["id"]
    for headers, report_id in ((demo["felipe"], procurement_id), (demo["lucia"], ops_id)):
        response = client.get(f"/internal-reports/{report_id}", headers=headers)
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "out_of_scope"
    response = client.put(
        f"/internal-reports/{ops_id}", headers=demo["employee"],
        json={"title": "Changed", "body": "Changed"},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "insufficient_capability"
    assert client.get("/roles", headers=demo["felipe"]).status_code == 403
    assert client.get(f"/internal-reports/{procurement_id}", headers=demo["admin"]).status_code == 200
    assert client.put(
        f"/internal-reports/{procurement_id}", headers=demo["admin"],
        json={"title": "Admin edit", "body": "Cross-department edit"},
    ).status_code == 200


def test_assignment_axes_and_existing_token(client, demo):
    admin = demo["admin"]
    felipe_before = client.get("/auth/me", headers=demo["felipe"]).json()["user"]
    lucia_before = client.get("/auth/me", headers=demo["lucia"]).json()["user"]
    assert client.patch(
        f"/users/{lucia_before['id']}/assignment", headers=demo["felipe"],
        json={"department_id": demo["marketing_id"]},
    ).status_code == 403
    assert client.patch(
        f"/users/{lucia_before['id']}/assignment", headers=admin, json={"role_id": None},
    ).status_code == 422
    assert client.patch(
        f"/users/{lucia_before['id']}/assignment", headers=admin,
        json={"department_id": demo["marketing_id"]},
    ).status_code == 200
    lucia_after = client.get("/auth/me", headers=demo["lucia"]).json()["user"]
    assert lucia_after["role_id"] == lucia_before["role_id"]
    assert lucia_after["department_id"] == demo["marketing_id"]
    assert client.get("/internal-reports", headers=demo["lucia"]).json() == []

    assert client.patch(
        f"/users/{felipe_before['id']}/assignment", headers=admin,
        json={"role_id": demo["employee_role_id"]},
    ).status_code == 200
    felipe_after = client.get("/auth/me", headers=demo["felipe"]).json()["user"]
    assert felipe_after["department_id"] == felipe_before["department_id"]
    assert felipe_after["role"] == "employee"
    report_id = client.get("/internal-reports", headers=demo["felipe"]).json()[0]["id"]
    assert client.put(
        f"/internal-reports/{report_id}", headers=demo["felipe"],
        json={"title": "Denied", "body": "Denied"},
    ).status_code == 403
    assert client.get("/profiles/me", headers=demo["felipe"]).status_code == 200


def test_unassigned_user_cannot_access_internal_http_routes(client, demo, sqlite_engine):
    headers = demo["felipe"]
    user_uuid = UUID(client.get("/auth/me", headers=headers).json()["user"]["uuid"])
    with Session(sqlite_engine) as session:
        assignment = session.exec(
            select(UserAssignment).where(UserAssignment.user_uuid == user_uuid)
        ).one()
        session.delete(assignment)
        session.commit()

    requests = [
        ("GET", "/inventory/products"),
        ("GET", "/rfp-requests"),
        ("GET", "/rfp-requests/events"),
        ("POST", "/agent/query"),
        ("POST", "/knowledge/query"),
        ("POST", "/chat/sessions"),
        ("GET", "/chat/sessions/example"),
    ]
    for method, path in requests:
        response = client.request(method, path, headers=headers, json={})
        assert response.status_code == 403, path
        assert response.json()["detail"]["code"] == "assignment_required", path
    assert client.get("/auth/me", headers=headers).status_code == 200
    assert client.get("/profiles/me", headers=headers).status_code == 200


def test_assigned_user_reaches_existing_internal_http_routes(client, demo):
    headers = demo["felipe"]
    user_id = client.get("/auth/me", headers=headers).json()["user"]["id"]
    assert client.put(
        f"/users/{user_id}/locations", headers=demo["admin"], json={"locations": ["MED-001"]},
    ).status_code == 200
    assert client.get("/inventory/products?local_id=MED-001", headers=headers).status_code == 200
    assert client.get("/rfp-requests", headers=headers).status_code == 200
    assert client.get("/chat/sessions/example", headers=headers).status_code == 404
    assert client.post("/chat/sessions", headers=headers, json={}).status_code == 422
    assert client.post("/agent/query", headers=headers, json={}).status_code == 422
    assert client.post("/knowledge/query", headers=headers, json={}).status_code == 422


def test_inventory_scopes_locations_departments_and_historical_movements(client, demo, sqlite_engine):
    admin, felipe, lucia = demo["admin"], demo["felipe"], demo["lucia"]
    admin_user = client.get("/auth/me", headers=admin).json()["user"]
    ops_user = client.get("/auth/me", headers=felipe).json()["user"]
    procurement_user = client.get("/auth/me", headers=lucia).json()["user"]
    assert client.get("/inventory/products?local_id=MED-001", headers=felipe).status_code == 403
    for user, locations in ((admin_user, ["MED-001"]), (ops_user, ["MED-001"]),
                            (procurement_user, ["MED-001", "MIA-001"])):
        assert client.put(
            f"/users/{user['id']}/locations", headers=admin, json={"locations": locations},
        ).status_code == 200
    assert client.get(f"/users/{ops_user['id']}/locations", headers=felipe).status_code == 403
    assert client.put(
        f"/users/{ops_user['id']}/locations", headers=admin,
        json={"locations": ["MED-001", "MED-001"]},
    ).status_code == 422

    product = {"sku": "ACCESS-001", "name": "Test", "category": "carne", "unit_of_measure": "kg"}
    assert client.post("/inventory/products", headers=felipe, json=product).status_code == 403
    created = client.post("/inventory/products", headers=admin, json=product)
    assert created.status_code == 201
    product_id = created.json()["id"]
    for headers, location, quantity in ((felipe, "MED-001", "10"), (lucia, "MED-001", "7"),
                                       (lucia, "MIA-001", "3")):
        response = client.post("/inventory/orders/inbound", headers=headers, json={
            "ingredient_id": product_id, "local_id": location, "quantity": quantity,
        })
        assert response.status_code == 201
    for headers, expected in ((felipe, "10"), (lucia, "7")):
        response = client.get(f"/inventory/products/{product_id}?local_id=MED-001", headers=headers)
        assert response.status_code == 200
        assert Decimal(response.json()["current_stock"]) == Decimal(expected)
    assert client.get(f"/inventory/products/{product_id}?local_id=MIA-001", headers=felipe).status_code == 403
    assert client.get(
        f"/inventory/products/{product_id}?local_id=MED-001&department_id={procurement_user['department_id']}",
        headers=felipe,
    ).status_code == 403
    assert client.post("/inventory/orders/inbound", headers=felipe, json={
        "ingredient_id": product_id, "local_id": "MED-001", "quantity": "1",
        "department_id": procurement_user["department_id"],
    }).status_code == 403
    assert len(client.get("/inventory/orders", headers=felipe).json()["orders"]) == 1
    assert len(client.get("/inventory/orders", headers=lucia).json()["orders"]) == 2
    admin_stock = client.get(
        f"/inventory/products/{product_id}?local_id=MED-001&department_id={procurement_user['department_id']}",
        headers=admin,
    )
    assert Decimal(admin_stock.json()["current_stock"]) == Decimal("7")

    with Session(sqlite_engine) as session:
        session.add(IngredientEntry(
            ingredient_id=uuid.UUID(product_id), local_id="MED-001", quantity=Decimal("100"),
            user_uuid=uuid.UUID(admin_user["uuid"]), department_id=None,
        ))
        session.commit()
    historical = client.get("/inventory/orders?include_unassigned=true", headers=admin)
    assert historical.status_code == 200 and len(historical.json()["orders"]) == 1
    assert client.get("/inventory/orders?include_unassigned=true", headers=felipe).status_code == 403
    assert Decimal(client.get(
        f"/inventory/products/{product_id}?local_id=MED-001", headers=felipe,
    ).json()["current_stock"]) == Decimal("10")
    too_large = client.post("/inventory/orders/outbound", headers=felipe, json={
        "ingredient_id": product_id, "local_id": "MED-001", "quantity": "11",
    })
    assert too_large.status_code == 400
    valid_exit = client.post("/inventory/orders/outbound", headers=felipe, json={
        "ingredient_id": product_id, "local_id": "MED-001", "quantity": "4",
    })
    assert valid_exit.status_code == 201
    assert Decimal(client.get(
        f"/inventory/products/{product_id}?local_id=MED-001", headers=felipe,
    ).json()["current_stock"]) == Decimal("6")
    assert client.put(
        f"/users/{ops_user['id']}/locations", headers=admin, json={"locations": []},
    ).status_code == 200
    assert client.get("/inventory/products?local_id=MED-001", headers=felipe).status_code == 403


def test_public_registration_waits_for_admin_activation(client, demo):
    payload = {"email": "new@brasaland.example", "password": "Password123", "name": "New User"}
    assert client.post("/users", json=payload).status_code == 401
    assert client.post("/auth/register", json={**payload, "role": "admin"}).status_code == 422
    response = client.post("/auth/register", json=payload)
    assert response.status_code == 201
    user_id = response.json()["id"]
    assert client.post("/auth/login", json=payload).status_code == 403
    assert client.patch(
        f"/users/{user_id}/assignment", headers=demo["admin"],
        json={"role_id": demo["employee_role_id"], "department_id": demo["marketing_id"], "activate": True},
    ).status_code == 200
    login = client.post("/auth/login", json={"email": payload["email"], "password": payload["password"]})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    me = client.get("/auth/me", headers=headers).json()["user"]
    assert me["role"] == "employee" and me["department_code"] == "marketing"
    assert client.get("/profiles/me", headers=headers).status_code == 200


def test_duplicate_identity_is_rejected(client, demo, test_db):
    user = client.get("/auth/me", headers=demo["felipe"]).json()["user"]
    table = test_db.table("users")
    table.insert({
        "uuid": user["uuid"], "email": "duplicate@example.com", "hashed_password": "unused",
        "role": "user", "is_active": True, "created_at": "2026-01-01",
    })
    assert client.get("/internal-reports", headers=demo["felipe"]).status_code == 403


def test_admin_manages_access_catalog_without_changing_canonical_rank(client, demo):
    headers = demo["admin"]
    role = client.post("/roles", headers=headers, json={"code": "auditor", "name": "Auditor", "rank": 1})
    assert role.status_code == 201
    role_id = role.json()["id"]
    assert client.get(f"/roles/{role_id}", headers=headers).status_code == 200
    assert client.put(f"/roles/{role_id}", headers=headers, json={"name": "Auditor renamed"}).json()["name"] == "Auditor renamed"
    assert client.put(f"/roles/{role_id}", headers=headers, json={"name": "Auditor", "rank": 3}).status_code == 422
    department = client.post("/departments", headers=headers, json={"code": "audit", "name": "Audit"})
    assert department.status_code == 201
    department_id = department.json()["id"]
    assert client.get(f"/departments/{department_id}", headers=headers).status_code == 200
    assert client.put(f"/departments/{department_id}", headers=headers, json={"name": "Audit renamed"}).json()["name"] == "Audit renamed"
    admin = client.get("/auth/me", headers=headers).json()["user"]
    assert client.patch(
        f"/users/{admin['id']}/assignment", headers=headers, json={"role_id": demo["employee_role_id"]},
    ).status_code == 409


def test_incidents_are_scoped_before_listing_and_aggregation(client, demo, test_db):
    service = IncidentService(IncidentRepository(test_db.table("incidents")))
    app.dependency_overrides[_get_service] = lambda: service
    historical = service.create_incident(
        title="Historical incident", description="Historical data",
        category="SUPPLY", branch="COL-01",
    )
    payload = {
        "title": "New incident", "description": "Supply problem",
        "category": "SUPPLY", "branch": "COL-01",
    }
    ops = client.post("/api/incidents", headers=demo["felipe"], json=payload)
    procurement = client.post("/api/incidents", headers=demo["lucia"], json=payload)
    assert ops.status_code == procurement.status_code == 201
    ops_id, procurement_id = ops.json()["id"], procurement.json()["id"]
    assert [row["id"] for row in client.get("/api/incidents", headers=demo["felipe"]).json()] == [ops_id]
    assert client.get("/api/incidents/summary", headers=demo["felipe"]).json()["total"] == 1
    assert client.get(f"/api/incidents/{procurement_id}", headers=demo["felipe"]).status_code == 403
    assert client.get(f"/api/incidents/{historical.id}", headers=demo["felipe"]).status_code == 403
    assert client.get(f"/api/incidents/{historical.id}", headers=demo["admin"]).status_code == 200
    assert client.patch(
        f"/api/incidents/{ops_id}/status", headers=demo["employee"], json={"status": "in_progress"}
    ).status_code == 403
    assert client.patch(
        f"/api/incidents/{ops_id}/status", headers=demo["felipe"], json={"status": "in_progress"}
    ).status_code == 200


def test_suppliers_scope_cached_reads_and_write_actions(client, demo):
    payload = {
        "nombre": "Supplier", "pais": "Colombia", "contactoNombre": "Contact",
        "contactoEmail": "contact@example.com", "contactoTelefono": "123456",
        "categoriasQueProvee": ["carne"], "tiempoEntregaDias": 2,
        "montoMinimoOrden": 100, "moneda": "COP", "status": "activo",
    }
    historical = create_supplier(SupplierCreate(**payload))
    ops = client.post("/api/suppliers", headers=demo["felipe"], json=payload)
    procurement = client.post("/api/suppliers", headers=demo["lucia"], json=payload)
    assert ops.status_code == procurement.status_code == 201
    ops_id, procurement_id = ops.json()["id"], procurement.json()["id"]
    for headers, expected in ((demo["felipe"], ops_id), (demo["lucia"], procurement_id)):
        for _ in range(2):
            listing = client.get("/api/suppliers", headers=headers).json()
            assert [item["id"] for item in listing["suppliers"]] == [expected]
    assert client.get(f"/api/suppliers/{procurement_id}", headers=demo["admin"]).status_code == 200
    assert client.get(f"/api/suppliers/{procurement_id}", headers=demo["felipe"]).status_code == 403
    assert client.get(f"/api/suppliers/{historical.id}", headers=demo["felipe"]).status_code == 403
    assert client.patch(
        f"/api/suppliers/{ops_id}/rate", headers=demo["employee"], json={"montoMinimoOrden": 200}
    ).status_code == 403
    assert client.post(
        f"/api/suppliers/{ops_id}/confirm", headers=demo["felipe"], json={"action": "delete"}
    ).status_code == 403


def test_incident_analysis_export_is_isolated_by_user_and_department(client, demo):
    fixture = Path(__file__).resolve().parents[3] / "docs" / "incidents-brasaland.csv"
    with fixture.open("rb") as file:
        response = client.post(
            "/api/incidents/analyze", headers=demo["felipe"],
            files={"file": ("incidents.csv", file, "text/csv")},
        )
    assert response.status_code == 200
    assert client.get("/api/incidents/results/export", headers=demo["felipe"]).status_code == 200
    assert client.get("/api/incidents/results/export", headers=demo["lucia"]).status_code == 404
