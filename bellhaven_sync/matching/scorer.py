"""Pure matching, decoy detection, and duplicate-survivor ranking logic."""

from __future__ import annotations

from typing import Any

from bellhaven_sync.matching.normalizer import (
    is_po_box,
    normalize_phone,
    normalize_street,
    normalize_text,
    normalize_zip5,
)
from bellhaven_sync.models import CRMAccount, CRMContact, WebsiteLocation

_GENERIC_NAME_TOKENS = {
    "bellhaven",
    "senior",
    "living",
    "care",
    "center",
    "centre",
    "nursing",
    "rehab",
    "rehabilitation",
    "assisted",
    "memory",
    "health",
    "healthcare",
    "communities",
    "community",
    "manor",
    "gardens",
    "commons",
    "campus",
    "at",
    "of",
    "the",
    "and",
}


def is_parent_account(account: CRMAccount) -> bool:
    """Return True if an account is a corporate parent record rather than a facility."""
    return "(Parent Account)" in account.name or (
        not account.parent_id and not account.billing_street.strip()
    )


def is_superseded_account(account: CRMAccount) -> bool:
    """Return True if an account was already retired as a duplicate or linked to a CHOW successor."""
    return bool(account.duplicate_of_account.strip() or account.chow_current_account.strip())


def _admin_matches(location: WebsiteLocation, contacts: list[CRMContact]) -> bool:
    web_admin = normalize_text(location.administrator)
    if not web_admin:
        return False
    return any(
        c.is_active and normalize_text(c.name) == web_admin for c in contacts
    )


def _corroborating_signals(
    location: WebsiteLocation,
    account: CRMAccount,
    contacts: list[CRMContact],
    base_signal: str,
) -> list[str]:
    signals = [base_signal]
    if normalize_text(account.name) == normalize_text(location.name):
        signals.append("exact_name")
    if normalize_zip5(account.billing_zip) == normalize_zip5(location.zip):
        signals.append("exact_zip")
    if normalize_phone(account.phone) and normalize_phone(account.phone) == normalize_phone(location.phone):
        signals.append("exact_phone")
    if _admin_matches(location, contacts):
        signals.append("admin_contact_match")
    return signals


def _distinctive_tokens(name: str) -> set[str]:
    return {t for t in normalize_text(name).split() if t not in _GENERIC_NAME_TOKENS}


def find_location_matches(
    location: WebsiteLocation,
    accounts: list[CRMAccount],
    contacts_by_account: dict[str, list[CRMContact]],
) -> tuple[list[tuple[CRMAccount, list[str]]], list[dict[str, Any]]]:
    """Find matching CRM accounts and near-miss decoys for a website location.

    Returns `(matches_with_signals, near_misses)`.
    Near-misses are recorded as evidence only and never treated as matches.
    """
    web_street = normalize_street(location.address)
    web_city = normalize_text(location.city)
    web_state = normalize_text(location.state)
    web_zip = normalize_zip5(location.zip)
    web_name = normalize_text(location.name)
    web_phone = normalize_phone(location.phone)
    web_tokens = _distinctive_tokens(location.name)

    facility_accounts = [
        a for a in accounts if not is_parent_account(a) and not is_superseded_account(a)
    ]
    matches: list[tuple[CRMAccount, list[str]]] = []
    matched_ids: set[str] = set()

    # Primary match: exact normalized physical street + city + state.
    for account in facility_accounts:
        acc_street = normalize_street(account.billing_street)
        acc_city = normalize_text(account.billing_city)
        acc_state = normalize_text(account.billing_state)
        if web_street and acc_street == web_street and acc_city == web_city and acc_state == web_state:
            signals = _corroborating_signals(
                location,
                account,
                contacts_by_account.get(account.account_id, []),
                "exact_normalized_address",
            )
            matches.append((account, signals))
            matched_ids.add(account.account_id)

    # Secondary match: P.O. Box billing address in same city+state with strong corroboration.
    if not matches:
        for account in facility_accounts:
            if not is_po_box(account.billing_street):
                continue
            acc_city = normalize_text(account.billing_city)
            acc_state = normalize_text(account.billing_state)
            if acc_city != web_city or acc_state != web_state:
                continue
            contacts = contacts_by_account.get(account.account_id, [])
            same_name = normalize_text(account.name) == web_name
            same_phone = bool(web_phone and normalize_phone(account.phone) == web_phone)
            same_admin = _admin_matches(location, contacts)
            if same_name or same_phone or same_admin:
                signals = _corroborating_signals(
                    location,
                    account,
                    contacts,
                    "po_box_city_state_corroborated",
                )
                matches.append((account, signals))
                matched_ids.add(account.account_id)

    # Near-miss / decoy detection for reviewer evidence only.
    near_misses: list[dict[str, Any]] = []
    for account in facility_accounts:
        if account.account_id in matched_ids:
            continue
        acc_city = normalize_text(account.billing_city)
        acc_state = normalize_text(account.billing_state)
        acc_zip = normalize_zip5(account.billing_zip)
        acc_name = normalize_text(account.name)

        if acc_name == web_name and acc_state != web_state:
            near_misses.append(
                {
                    "account_id": account.account_id,
                    "name": account.name,
                    "parent_name": account.parent_name,
                    "address": f"{account.billing_street}, {account.billing_city}, {account.billing_state} {account.billing_zip}",
                    "reason": "Same name in different state (rejected as false name collision)",
                }
            )
        elif acc_city == web_city and acc_state == web_state and acc_zip == web_zip and not is_po_box(account.billing_street):
            overlap = web_tokens & _distinctive_tokens(account.name)
            if len(overlap) >= 1:
                near_misses.append(
                    {
                        "account_id": account.account_id,
                        "name": account.name,
                        "parent_name": account.parent_name,
                        "address": f"{account.billing_street}, {account.billing_city}, {account.billing_state} {account.billing_zip}",
                        "reason": (
                            f"Same city/state/ZIP and overlapping tokens {sorted(overlap)}, "
                            "but different physical street address (not matched)"
                        ),
                    }
                )

    return matches, near_misses


def select_surviving_account(
    location: WebsiteLocation,
    candidates: list[CRMAccount],
    bellhaven_parent_id: str,
    contacts_by_account: dict[str, list[CRMContact]],
) -> tuple[CRMAccount, list[CRMAccount], list[str]]:
    """Deterministically select the surviving account and losers for a duplicate cluster."""

    def rank_key(account: CRMAccount) -> tuple[Any, ...]:
        contacts = contacts_by_account.get(account.account_id, [])
        active_contacts = [c for c in contacts if c.is_active]
        has_billing = 1 if (account.lifetime_revenue > 0 or account.outstanding_ar > 0) else 0
        under_bellhaven = 1 if account.parent_id == bellhaven_parent_id else 0
        admin_match = 1 if _admin_matches(location, contacts) else 0
        phone_match = (
            1
            if normalize_phone(account.phone)
            and normalize_phone(account.phone) == normalize_phone(location.phone)
            else 0
        )
        exact_name = 1 if normalize_text(account.name) == normalize_text(location.name) else 0
        has_parent = 1 if bool(account.parent_id) else 0
        exact_street = (
            1 if account.billing_street.strip().lower() == location.address.strip().lower() else 0
        )
        return (
            has_billing,
            under_bellhaven,
            admin_match,
            phone_match,
            len(active_contacts),
            exact_name,
            has_parent,
            exact_street,
            account.account_id,
        )

    ranked = sorted(candidates, key=rank_key, reverse=True)
    survivor = ranked[0]
    losers = ranked[1:]

    surv_contacts = contacts_by_account.get(survivor.account_id, [])
    rationale = [
        f"Selected survivor {survivor.account_id} ({survivor.name})",
        f"parent={survivor.parent_name or 'NONE'}, rev={survivor.lifetime_revenue}, ar={survivor.outstanding_ar}",
        f"active_contacts={len([c for c in surv_contacts if c.is_active])}, admin_match={_admin_matches(location, surv_contacts)}",
        f"phone_match={normalize_phone(survivor.phone) == normalize_phone(location.phone)}",
    ]
    return survivor, losers, rationale
