"""HTTP client for the MCP -> Brasaland API boundary (boundary 2).

- Every backend request carries the delegated Brasaland user JWT. The API
  validates that JWT and resolves the user's current assignment.
- A hard method policy makes the inventory surface read-only *by construction*:
  any non-GET attempt against /inventory/* raises before a single byte hits the
  network. This is the server-side rejection backing the read-only tools.
- Timeouts are explicit; redirects are never followed; request bodies, tokens
  and error details are never logged.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Optional

import httpx

delegated_user_token: ContextVar[str | None] = ContextVar("delegated_user_token", default=None)


class BackendTimeout(Exception):
    """The Brasaland API exceeded the configured timeout."""


class BackendUnavailable(Exception):
    """The Brasaland API is unreachable or returned a server error."""


class BackendAuthError(Exception):
    """A delegated backend user identity is missing."""


class WriteNotAllowedError(Exception):
    """A write operation was attempted against a read-only backend surface."""

    def __init__(self, method: str, path: str):
        super().__init__(f"{method} {path} is not allowed: read-only surface")
        self.method = method
        self.path = path


# Hard allowlist of (method, path-prefix) the MCP may issue. Anything else is
# rejected locally, before any HTTP call. Inventory is GET-only by design.
_ALLOWED_CALLS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/incidents"),
    ("POST", "/api/incidents"),
    ("PATCH", "/api/incidents/"),  # only /{id}/status, refined in _check_policy
    ("GET", "/inventory/products"),
)

@dataclass(frozen=True)
class BackendResponse:
    status_code: int
    body: Any
    ok: bool


def _check_policy(method: str, path: str) -> None:
    """Reject anything outside the allowlist before it reaches the network."""
    if method == "PATCH" and path.startswith("/api/incidents/"):
        if not path.endswith("/status"):
            raise WriteNotAllowedError(method, path)
        return
    for allowed_method, allowed_prefix in _ALLOWED_CALLS:
        if method == allowed_method and path.startswith(allowed_prefix):
            return
    raise WriteNotAllowedError(method, path)


class BrasalandBackend:
    """Typed, policy-checked HTTP client towards the real Brasaland API."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 5.0,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
            follow_redirects=False,
            transport=transport,
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
    ) -> BackendResponse:
        """Issue a policy-checked call using the delegated user identity."""
        _check_policy(method, path)
        response = self._send(method, path, params=params, json_body=json_body)
        body: Any = None
        if response.status_code != 204:
            try:
                body = response.json()
            except ValueError:
                body = None
        return BackendResponse(
            status_code=response.status_code,
            body=body,
            ok=200 <= response.status_code < 300,
        )

    def _send(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]],
        json_body: Optional[dict[str, Any]],
    ) -> httpx.Response:
        token = delegated_user_token.get()
        if not token:
            raise BackendAuthError("Delegated user identity required")
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        try:
            return self._client.request(
                method, path, params=params, json=json_body, headers=headers
            )
        except httpx.TimeoutException as exc:
            raise BackendTimeout(f"{method} {path} timed out") from exc
        except httpx.HTTPError as exc:
            raise BackendUnavailable(f"{method} {path} failed") from exc

    def close(self) -> None:
        self._client.close()
