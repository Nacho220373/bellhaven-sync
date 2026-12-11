"""Pure domain models for website locations and Meridian CRM entities."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class WebsiteLocation:
    """A Bellhaven community scraped from the public website."""

    name: str
    slug: str
    address: str
    city: str
    state: str
    zip: str
    care_offerings: tuple[str, ...]
    administrator: str
    phone: str
    url: str
    discovered_from: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Convert to a JSON-serializable dictionary."""
        data = asdict(self)
        data["care_offerings"] = list(self.care_offerings)
        data["discovered_from"] = list(self.discovered_from)
        return data


@dataclass(frozen=True)
class CRMAccount:
    """An account record from the Meridian CRM `/accounts` endpoint."""

    account_id: str
    name: str
    parent_id: str
    parent_name: str
    billing_street: str
    billing_city: str
    billing_state: str
    billing_zip: str
    care_type: str
    status: str
    phone: str
    lifetime_revenue: float | int
    outstanding_ar: float | int
    chow_current_account: str
    duplicate_of_account: str
    note: str
    created_by_candidate: bool
    updated_at: str

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> CRMAccount:
        """Build a CRMAccount from an API JSON object."""
        return cls(
            account_id=str(payload.get("account_id", "")),
            name=str(payload.get("name", "") or ""),
            parent_id=str(payload.get("parent_id", "") or ""),
            parent_name=str(payload.get("parent_name", "") or ""),
            billing_street=str(payload.get("billing_street", "") or ""),
            billing_city=str(payload.get("billing_city", "") or ""),
            billing_state=str(payload.get("billing_state", "") or ""),
            billing_zip=str(payload.get("billing_zip", "") or ""),
            care_type=str(payload.get("care_type", "") or ""),
            status=str(payload.get("status", "") or ""),
            phone=str(payload.get("phone", "") or ""),
            lifetime_revenue=payload.get("lifetime_revenue") or 0,
            outstanding_ar=payload.get("outstanding_ar") or 0,
            chow_current_account=str(payload.get("chow_current_account", "") or ""),
            duplicate_of_account=str(payload.get("duplicate_of_account", "") or ""),
            note=str(payload.get("note", "") or ""),
            created_by_candidate=bool(payload.get("created_by_candidate", False)),
            updated_at=str(payload.get("updated_at", "") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        """Convert to a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class CRMContact:
    """A contact record from the Meridian CRM `/contacts` endpoint."""

    contact_id: str
    account_id: str
    name: str
    title: str
    email: str
    phone: str
    is_active: bool
    created_by_candidate: bool
    updated_at: str

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> CRMContact:
        """Build a CRMContact from an API JSON object."""
        return cls(
            contact_id=str(payload.get("contact_id", "")),
            account_id=str(payload.get("account_id", "") or ""),
            name=str(payload.get("name", "") or ""),
            title=str(payload.get("title", "") or ""),
            email=str(payload.get("email", "") or ""),
            phone=str(payload.get("phone", "") or ""),
            is_active=bool(payload.get("is_active", False)),
            created_by_candidate=bool(payload.get("created_by_candidate", False)),
            updated_at=str(payload.get("updated_at", "") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        """Convert to a JSON-serializable dictionary."""
        return asdict(self)
