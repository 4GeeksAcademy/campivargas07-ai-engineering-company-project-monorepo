"""Tests for RFP intake Parte 1."""
from __future__ import annotations

import io
import uuid

import pytest
from pypdf import PdfWriter
from fastapi.testclient import TestClient


def _make_pdf_bytes(text: str = "Sample RFP content") -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_create_rfp_returns_202_and_ticket_id(client: TestClient, auth_headers: dict):
    pdf = _make_pdf_bytes()
    files = {"file": ("sample.pdf", pdf, "application/pdf")}
    res = client.post("/rfp-requests", headers=auth_headers, files=files)
    assert res.status_code == 202
    data = res.json()
    assert "ticket_id" in data
    assert data["status"] == "analizando"


def test_get_rfp_status_after_create(client: TestClient, auth_headers: dict):
    pdf = _make_pdf_bytes()
    files = {"file": ("sample.pdf", pdf, "application/pdf")}
    created = client.post("/rfp-requests", headers=auth_headers, files=files).json()
    ticket_id = created["ticket_id"]
    res = client.get(f"/rfp-requests/{ticket_id}", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["ticket_id"] == ticket_id
    assert data["status"] in ("analizando", "descartado", "analisis_completo")


def test_get_rfp_result_endpoint(client: TestClient, auth_headers: dict):
    pdf = _make_pdf_bytes()
    files = {"file": ("sample.pdf", pdf, "application/pdf")}
    created = client.post("/rfp-requests", headers=auth_headers, files=files).json()
    ticket_id = created["ticket_id"]
    res = client.get(f"/rfp-requests/{ticket_id}/result", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["ticket_id"] == ticket_id


def test_get_unknown_ticket_404(client: TestClient, auth_headers: dict):
    res = client.get(f"/rfp-requests/{uuid.uuid4()}", headers=auth_headers)
    assert res.status_code == 404


def test_idempotency_same_file_returns_same_ticket(client: TestClient, auth_headers: dict):
    pdf = _make_pdf_bytes()
    files = {"file": ("sample.pdf", pdf, "application/pdf")}
    first = client.post("/rfp-requests", headers=auth_headers, files=files).json()
    second = client.post("/rfp-requests", headers=auth_headers, files=files).json()
    assert first["ticket_id"] == second["ticket_id"]


def test_participants_require_explicit_grant_and_current_department(
    client, auth_headers, assigned_admin_headers, db_session, test_db, monkeypatch
):
    from app.domains.access.models import Department, UserAssignment
    from app.domains.auth.service import decode_access_token
    from sqlmodel import select

    monkeypatch.setattr("app.domains.rfp.service.process_rfp_ticket", lambda *args: None)
    employee_id = int(decode_access_token(auth_headers["Authorization"].split()[1])["sub"])
    admin_id = int(decode_access_token(assigned_admin_headers["Authorization"].split()[1])["sub"])
    created = client.post(
        "/rfp-requests", headers=auth_headers,
        files={"file": ("sample.pdf", _make_pdf_bytes(), "application/pdf")},
    )
    assert created.status_code == 202
    ticket_id = created.json()["ticket_id"]
    assert client.get(f"/rfp-requests/{ticket_id}", headers=assigned_admin_headers).status_code == 403
    assert client.get("/rfp-requests", headers=assigned_admin_headers).json() == []
    assert client.post(f"/rfp-requests/{ticket_id}/generate", headers=auth_headers).status_code == 403
    assert client.put(
        f"/rfp-requests/{ticket_id}/participants/{admin_id}", headers=auth_headers
    ).status_code == 403
    assert client.put(
        f"/rfp-requests/{ticket_id}/participants/{admin_id}", headers=assigned_admin_headers
    ).status_code == 200
    assert client.get(f"/rfp-requests/{ticket_id}", headers=assigned_admin_headers).status_code == 200
    assert client.post(
        f"/rfp-requests/{ticket_id}/approvals/ceo",
        headers=assigned_admin_headers,
        json={"decision": "approve", "comment": ""},
    ).status_code == 403
    admin = test_db.table("users").get(doc_id=admin_id)
    assert client.post(
        "/rfp-requests/approvers", headers=assigned_admin_headers,
        json={"department_id": "ceo", "user_uuid": admin["uuid"]},
    ).status_code == 201
    monkeypatch.setattr("app.domains.rfp.service.submit_approval_decision", lambda **kwargs: {"status": "ok"})
    assert client.post(
        f"/rfp-requests/{ticket_id}/approvals/ceo",
        headers=assigned_admin_headers,
        json={"decision": "approve", "comment": ""},
    ).status_code == 200

    employee = test_db.table("users").get(doc_id=employee_id)
    assignment = db_session.exec(
        select(UserAssignment).where(UserAssignment.user_uuid == uuid.UUID(employee["uuid"]))
    ).one()
    department = Department(code="finance", name="Finance")
    db_session.add(department)
    db_session.commit()
    assignment.department_id = department.id
    db_session.add(assignment)
    db_session.commit()
    assert client.get(f"/rfp-requests/{ticket_id}", headers=auth_headers).status_code == 403
    assert client.put(
        f"/rfp-requests/{ticket_id}/participants/{employee_id}", headers=assigned_admin_headers
    ).status_code == 200
    assert client.get(f"/rfp-requests/{ticket_id}", headers=auth_headers).status_code == 200
