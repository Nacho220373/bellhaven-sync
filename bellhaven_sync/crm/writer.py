"""Controlled write-enabled HTTP client for the Meridian CRM sandbox API."""

from __future__ import annotations

from typing import Any

import httpx


class MeridianCRMWriteClient:
    """Explicit write client for approved Meridian CRM mutations only."""

    def __init__(self, base_url: str, api_token: str, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {api_token}"},
            timeout=timeout,
            follow_redirects=True,
        )

    def __enter__(self) -> MeridianCRMWriteClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def get_account(self, account_id: str) -> dict[str, Any]:
        """Fetch live CRM account state for pre-flight verification before writing."""
        resp = self._client.get(f"/accounts/{account_id}")
        resp.raise_for_status()
        return dict(resp.json())

    def create_account(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create a new CRM account via `POST /accounts`."""
        resp = self._client.post("/accounts", json=payload)
        resp.raise_for_status()
        return dict(resp.json())

    def update_account(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update an existing CRM account via `PATCH /accounts/{account_id}`."""
        resp = self._client.patch(f"/accounts/{account_id}", json=payload)
        resp.raise_for_status()
        return dict(resp.json())

    def update_contact(self, contact_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update a CRM contact via `PATCH /contacts/{contact_id}` (e.g., reassign account_id)."""
        resp = self._client.patch(f"/contacts/{contact_id}", json=payload)
        resp.raise_for_status()
        return dict(resp.json())
