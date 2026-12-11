"""Read-only HTTP client for the Meridian CRM sandbox API."""

from __future__ import annotations

from typing import Any

import httpx

from bellhaven_sync.models import CRMAccount, CRMContact


class MeridianCRMReadClient:
    """Strictly read-only (GET-only) client for the Meridian CRM API."""

    def __init__(self, base_url: str, api_token: str, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {api_token}"},
            timeout=timeout,
            follow_redirects=True,
        )

    def __enter__(self) -> MeridianCRMReadClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def get_me(self) -> dict[str, Any]:
        """Return token metadata from `GET /me`."""
        resp = self._client.get("/me")
        resp.raise_for_status()
        return dict(resp.json())

    def _paginate(
        self,
        path: str,
        page_size: int,
        filters: dict[str, str],
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        page = 1
        active_filters = {k: v for k, v in filters.items() if v}

        while True:
            params: dict[str, Any] = {"page": page, "page_size": page_size, **active_filters}
            resp = self._client.get(path, params=params)
            resp.raise_for_status()
            payload = resp.json()
            batch = payload.get("data", [])
            records.extend(batch)
            total = payload.get("total", len(records))
            if not batch or len(records) >= total:
                break
            page += 1

        return records

    def list_accounts(self, page_size: int = 100, **filters: str) -> list[CRMAccount]:
        """Fetch all accounts matching optional query filters (`q`, `city`, `state`, `zip`, `street`, `parent_id`)."""
        rows = self._paginate("/accounts", page_size=page_size, filters=filters)
        return [CRMAccount.from_api(row) for row in rows]

    def get_account(self, account_id: str) -> CRMAccount:
        """Fetch a single account by ID."""
        resp = self._client.get(f"/accounts/{account_id}")
        resp.raise_for_status()
        return CRMAccount.from_api(resp.json())

    def list_contacts(self, page_size: int = 100, **filters: str) -> list[CRMContact]:
        """Fetch all contacts matching optional query filters (`account_id`, `q`)."""
        rows = self._paginate("/contacts", page_size=page_size, filters=filters)
        return [CRMContact.from_api(row) for row in rows]

    def get_contact(self, contact_id: str) -> CRMContact:
        """Fetch a single contact by ID."""
        resp = self._client.get(f"/contacts/{contact_id}")
        resp.raise_for_status()
        return CRMContact.from_api(resp.json())
