"""Unit tests for the backend client: hard method policy and delegation.

These prove the network-level layer of the read-only inventory design: write
attempts are rejected BEFORE any HTTP request exists.
"""

from __future__ import annotations

import httpx
import pytest

from brasaland_mcp.backend import (
    BackendAuthError,
    BackendTimeout,
    BackendUnavailable,
    BrasalandBackend,
    WriteNotAllowedError,
    delegated_user_token,
)


@pytest.fixture(autouse=True)
def delegated_identity():
    marker = delegated_user_token.set("test-user-jwt")
    yield
    delegated_user_token.reset(marker)


def _backend_with(handler, **kwargs) -> BrasalandBackend:
    return BrasalandBackend(
        "http://backend.test",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_inventory_writes_rejected_before_network():
    recorded = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append((request.method, request.url.path))
        return httpx.Response(200, json=[])

    backend = _backend_with(handler)
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        for path in ("/inventory/products", "/inventory/products/abc", "/inventory/orders/inbound"):
            with pytest.raises(WriteNotAllowedError):
                backend.request(method, path)
    assert recorded == []  # nothing ever reached the transport


def test_generic_incident_patch_rejected_only_status_allowed():
    backend = _backend_with(lambda request: httpx.Response(200, json={}))
    with pytest.raises(WriteNotAllowedError):
        backend.request("PATCH", "/api/incidents/3f2a9c1b4d5e")
    # the lifecycle route itself is allowed
    response = backend.request("PATCH", "/api/incidents/3f2a9c1b4d5e/status", json_body={"status": "in_progress"})
    assert response.status_code == 200


def test_disallowed_routes_rejected():
    backend = _backend_with(lambda request: httpx.Response(200, json={}))
    with pytest.raises(WriteNotAllowedError):
        backend.request("GET", "/inventory/orders")  # not in the tool surface
    with pytest.raises(WriteNotAllowedError):
        backend.request("DELETE", "/api/incidents/3f2a9c1b4d5e")
    with pytest.raises(WriteNotAllowedError):
        backend.request("GET", "/auth/me")
    with pytest.raises(WriteNotAllowedError):
        backend.request("POST", "/auth/login")


def test_timeout_maps_to_backend_timeout():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("boom", request=request)

    backend = _backend_with(handler)
    with pytest.raises(BackendTimeout):
        backend.request("GET", "/api/incidents")


def test_connect_error_maps_to_backend_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    backend = _backend_with(handler)
    with pytest.raises(BackendUnavailable):
        backend.request("GET", "/api/incidents")


def test_missing_delegation_fails_without_backend_request():
    requests = []
    backend = _backend_with(lambda request: requests.append(request))
    delegated_user_token.set(None)
    with pytest.raises(BackendAuthError):
        backend.request("GET", "/api/incidents")
    assert requests == []


def test_delegated_token_is_forwarded_without_service_retry():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(401, json={"detail": "expired"})

    backend = _backend_with(handler)
    assert backend.request("GET", "/api/incidents").status_code == 401
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == "Bearer test-user-jwt"
