"""Pure normalization and business-rule helpers for CRM reconciliation."""

from __future__ import annotations

import re

from bellhaven_sync.models import CRMAccount

CARE_OFFERING_MAP: dict[str, str] = {
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Independent Living": "Independent Living",
}

_STREET_TOKEN_REPLACEMENTS: dict[str, str] = {
    " northwest ": " nw ",
    " northeast ": " ne ",
    " southwest ": " sw ",
    " southeast ": " se ",
    " north ": " n ",
    " south ": " s ",
    " east ": " e ",
    " west ": " w ",
    " street ": " st ",
    " avenue ": " ave ",
    " boulevard ": " blvd ",
    " road ": " rd ",
    " drive ": " dr ",
    " lane ": " ln ",
    " court ": " ct ",
    " parkway ": " pkwy ",
    " pike ": " pk ",
    " terrace ": " ter ",
    " place ": " pl ",
    " circle ": " cir ",
    " highway ": " hwy ",
}

_PO_BOX_RE = re.compile(r"\bp\.?\s*o\.?\s*box\b", re.IGNORECASE)


def normalize_text(value: str) -> str:
    """Lowercase text, strip punctuation to spaces, and collapse whitespace."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (value or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_street(street: str) -> str:
    """Normalize street suffixes and directional words for deterministic matching."""
    padded = f" {normalize_text(street)} "
    for old, new in _STREET_TOKEN_REPLACEMENTS.items():
        padded = padded.replace(old, new)
    return re.sub(r"\s+", " ", padded).strip()


def is_po_box(street: str) -> bool:
    """Return True if a street string represents a P.O. Box billing address."""
    return bool(_PO_BOX_RE.search(street or ""))


def normalize_phone(phone: str) -> str:
    """Extract the last 10 numeric digits from a phone string."""
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else digits


def normalize_zip5(zip_code: str) -> str:
    """Extract the leading 5-digit ZIP code."""
    digits = re.sub(r"\D", "", zip_code or "")
    return digits[:5]


def map_care_offerings_to_crm(offerings: tuple[str, ...]) -> tuple[str, list[str]]:
    """Map website care offerings to `(primary_crm_care_type, all_compatible_crm_types)`."""
    mapped: list[str] = []
    for item in offerings:
        crm_type = CARE_OFFERING_MAP.get(item.strip(), item.strip())
        if crm_type and crm_type not in mapped:
            mapped.append(crm_type)
    primary = mapped[0] if mapped else ""
    return primary, mapped


def requires_chow(account: CRMAccount) -> bool:
    """Return True if Change-of-Ownership billing SOP applies (`lifetime_revenue > 0` AND `outstanding_ar > 0`)."""
    return bool(account.lifetime_revenue > 0 and account.outstanding_ar > 0)
