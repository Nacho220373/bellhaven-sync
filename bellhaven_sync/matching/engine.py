"""Reconciliation engine generating clean matches and reviewable proposals."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any

from bellhaven_sync.matching.normalizer import (
    is_po_box,
    map_care_offerings_to_crm,
    normalize_street,
    normalize_text,
    normalize_zip5,
    requires_chow,
)
from bellhaven_sync.matching.scorer import (
    find_location_matches,
    is_parent_account,
    is_superseded_account,
    select_surviving_account,
)
from bellhaven_sync.models import (
    CleanMatch,
    CRMAccount,
    CRMContact,
    ProposalDraft,
    ReconciliationResult,
    WebsiteLocation,
)


def _short_payload_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _account_snapshot(account: CRMAccount, contacts: list[CRMContact]) -> dict[str, Any]:
    return {
        "account_id": account.account_id,
        "name": account.name,
        "parent_id": account.parent_id,
        "parent_name": account.parent_name,
        "address": f"{account.billing_street}, {account.billing_city}, {account.billing_state} {account.billing_zip}".strip(", "),
        "care_type": account.care_type,
        "status": account.status,
        "phone": account.phone,
        "lifetime_revenue": account.lifetime_revenue,
        "outstanding_ar": account.outstanding_ar,
        "contacts": [
            {"contact_id": c.contact_id, "name": c.name, "title": c.title, "is_active": c.is_active}
            for c in contacts
        ],
    }


def _location_snapshot(location: WebsiteLocation) -> dict[str, Any]:
    return {
        "name": location.name,
        "slug": location.slug,
        "address": f"{location.address}, {location.city}, {location.state} {location.zip}",
        "care_offerings": list(location.care_offerings),
        "administrator": location.administrator,
        "phone": location.phone,
        "url": location.url,
        "discovered_from": list(location.discovered_from),
    }


class ReconciliationEngine:
    """Matches Bellhaven website locations against Meridian CRM accounts and emits proposals."""

    def _find_bellhaven_parent_id(self, accounts: list[CRMAccount]) -> str:
        for account in accounts:
            if (
                "Bellhaven Senior Living" in account.name
                and not account.parent_id
                and account.status == "Active"
            ):
                return account.account_id
        raise ValueError("Could not locate active 'Bellhaven Senior Living' parent account in CRM.")

    def _canonical_field_diffs(
        self,
        location: WebsiteLocation,
        account: CRMAccount,
    ) -> tuple[dict[str, Any], list[str], str]:
        patch: dict[str, Any] = {}
        reasons: list[str] = []
        confidence = "high"

        if account.name.strip() != location.name.strip():
            patch["name"] = location.name.strip()
            reasons.append(f"Name differs: CRM={account.name!r} vs Website={location.name!r}")

        if normalize_zip5(account.billing_zip) != normalize_zip5(location.zip):
            patch["billing_zip"] = location.zip
            reasons.append(f"ZIP differs: CRM={account.billing_zip!r} vs Website={location.zip!r}")

        if is_po_box(account.billing_street):
            patch["billing_street"] = location.address
            confidence = "medium"
            reasons.append(
                f"CRM billing_street is a P.O. Box ({account.billing_street!r}); "
                f"physical website street is {location.address!r}"
            )

        primary_care, compatible_cares = map_care_offerings_to_crm(location.care_offerings)
        if primary_care and (not account.care_type or account.care_type not in compatible_cares):
            patch["care_type"] = primary_care
            reasons.append(
                f"Care type incompatible: CRM={account.care_type!r} vs Website={list(location.care_offerings)}"
            )

        if account.status != "Active":
            patch["status"] = "Active"
            reasons.append(f"Account status is {account.status!r} instead of 'Active'")

        return patch, reasons, confidence

    def _build_create_proposal(
        self,
        location: WebsiteLocation,
        bellhaven_parent_id: str,
        near_misses: list[dict[str, Any]],
    ) -> ProposalDraft:
        primary_care, _ = map_care_offerings_to_crm(location.care_offerings)
        offerings_text = ", ".join(location.care_offerings)
        admin_text = f" Website Administrator: {location.administrator}." if location.administrator else ""
        create_payload = {
            "name": location.name,
            "parent_id": bellhaven_parent_id,
            "billing_street": location.address,
            "billing_city": location.city,
            "billing_state": location.state,
            "billing_zip": location.zip,
            "care_type": primary_care,
            "status": "Active",
            "phone": location.phone,
            "note": (
                f"Created from Bellhaven website listing ({location.url}). "
                f"Care offerings: {offerings_text}.{admin_text}"
            ),
        }
        return ProposalDraft(
            dedupe_key=f"create:{location.slug}",
            proposal_type="create_account",
            confidence="high",
            title=f"Create CRM account for {location.name}",
            summary=(
                f"Website community in {location.city}, {location.state} {location.zip} "
                "has no matching CRM account."
            ),
            target_account_id="",
            related_account_id="",
            website_slug=location.slug,
            proposed_action={
                "operation": "create_account",
                "create_payload": create_payload,
            },
            evidence={
                "website_location": _location_snapshot(location),
                "near_misses": near_misses,
            },
        )

    def _build_duplicate_proposals(
        self,
        location: WebsiteLocation,
        survivor: CRMAccount,
        losers: list[CRMAccount],
        rationale: list[str],
        contacts_by_account: dict[str, list[CRMContact]],
    ) -> list[ProposalDraft]:
        proposals: list[ProposalDraft] = []
        survivor_contacts = contacts_by_account.get(survivor.account_id, [])

        for loser in losers:
            loser_contacts = contacts_by_account.get(loser.account_id, [])
            active_loser_contacts = [c for c in loser_contacts if c.is_active]
            reassign_contacts = [
                {
                    "contact_id": c.contact_id,
                    "name": c.name,
                    "title": c.title,
                    "from_account_id": loser.account_id,
                    "to_account_id": survivor.account_id,
                }
                for c in active_loser_contacts
            ]
            warnings: list[str] = []
            if loser.lifetime_revenue > 0 or loser.outstanding_ar > 0:
                warnings.append(
                    f"Losing account has billing values (rev={loser.lifetime_revenue}, ar={loser.outstanding_ar})."
                )
            if active_loser_contacts:
                names = ", ".join(f"{c.name} ({c.title})" for c in active_loser_contacts)
                warnings.append(
                    f"Active contact(s) will be reassigned to surviving account {survivor.account_id}: {names}."
                )

            note_parts = [
                f"Marked Inactive as duplicate of {survivor.account_id} ({survivor.name}) for {location.name}.",
                f"Previous parent: {loser.parent_name or 'NONE'}.",
            ]
            if warnings:
                note_parts.extend(warnings)

            patch_payload = {
                "duplicate_of_account": survivor.account_id,
                "status": "Inactive",
                "note": " ".join(note_parts),
            }
            proposed_action: dict[str, Any] = {
                "operation": "patch_account",
                "account_id": loser.account_id,
                "patch_payload": patch_payload,
            }
            if reassign_contacts:
                proposed_action["reassign_contacts"] = reassign_contacts
            proposals.append(
                ProposalDraft(
                    dedupe_key=f"duplicate:{loser.account_id}:{survivor.account_id}",
                    proposal_type="mark_duplicate",
                    confidence="high",
                    title=f"Mark {loser.name} ({loser.account_id}) duplicate of {survivor.name}",
                    summary=(
                        f"Duplicate record at {location.address}, {location.city}, {location.state}. "
                        f"Keep {survivor.account_id} and mark {loser.account_id} Inactive."
                    ),
                    target_account_id=loser.account_id,
                    related_account_id=survivor.account_id,
                    website_slug=location.slug,
                    proposed_action=proposed_action,
                    evidence={
                        "website_location": _location_snapshot(location),
                        "losing_account": _account_snapshot(loser, loser_contacts),
                        "surviving_account": _account_snapshot(survivor, survivor_contacts),
                        "selection_rationale": rationale,
                        "warnings": warnings,
                    },
                )
            )
        return proposals

    def _evaluate_matched_account(
        self,
        location: WebsiteLocation,
        account: CRMAccount,
        signals: list[str],
        bellhaven_parent_id: str,
        contacts_by_account: dict[str, list[CRMContact]],
    ) -> tuple[CleanMatch | None, ProposalDraft | None]:
        contacts = contacts_by_account.get(account.account_id, [])
        patch_diffs, diff_reasons, diff_confidence = self._canonical_field_diffs(location, account)

        if account.parent_id != bellhaven_parent_id:
            if requires_chow(account):
                primary_care, _ = map_care_offerings_to_crm(location.care_offerings)
                offerings_text = ", ".join(location.care_offerings)
                admin_text = f" Website Administrator: {location.administrator}." if location.administrator else ""
                create_payload = {
                    "name": location.name,
                    "parent_id": bellhaven_parent_id,
                    "billing_street": location.address,
                    "billing_city": location.city,
                    "billing_state": location.state,
                    "billing_zip": location.zip,
                    "care_type": primary_care,
                    "status": "Active",
                    "phone": location.phone,
                    "note": (
                        f"CHOW successor created under Bellhaven Senior Living from website ({location.url}). "
                        f"Prior account {account.account_id} preserved under {account.parent_name or 'prior parent'}. "
                        f"Care offerings: {offerings_text}.{admin_text}"
                    ),
                }
                old_account_patch = {
                    "chow_current_account": "<NEW_ACCOUNT_ID>",
                    "note": (
                        f"CHOW to Bellhaven Senior Living: old account preserved (lifetime_revenue="
                        f"{account.lifetime_revenue}, outstanding_ar={account.outstanding_ar}). "
                        "Linked via chow_current_account to new Bellhaven account."
                    ),
                }
                return None, ProposalDraft(
                    dedupe_key=f"chow_reparent:{account.account_id}:{bellhaven_parent_id}",
                    proposal_type="chow_reparent",
                    confidence="high",
                    title=f"CHOW: Create Bellhaven account for {location.name} (preserve {account.account_id})",
                    summary=(
                        f"Account has lifetime_revenue={account.lifetime_revenue} and "
                        f"outstanding_ar={account.outstanding_ar} under {account.parent_name or 'NONE'}. "
                        "Create new Bellhaven account and set chow_current_account on old account."
                    ),
                    target_account_id=account.account_id,
                    related_account_id="",
                    website_slug=location.slug,
                    proposed_action={
                        "operation": "chow_create_and_link",
                        "old_account_id": account.account_id,
                        "create_payload": create_payload,
                        "old_account_patch": old_account_patch,
                    },
                    evidence={
                        "match_signals": signals,
                        "chow_trigger": {
                            "lifetime_revenue": account.lifetime_revenue,
                            "outstanding_ar": account.outstanding_ar,
                            "rule": "lifetime_revenue > 0 AND outstanding_ar > 0 -> preserve old parent_id",
                        },
                        "website_location": _location_snapshot(location),
                        "crm_account": _account_snapshot(account, contacts),
                    },
                )

            # Direct re-parent allowed when revenue == 0 or AR == 0.
            reparent_patch = {"parent_id": bellhaven_parent_id, **patch_diffs}
            offerings_extra = (
                f" Website care offerings: {', '.join(location.care_offerings)}."
                if len(location.care_offerings) > 1
                else ""
            )
            reparent_patch["note"] = (
                f"Re-parented from {account.parent_name or 'NONE'} to Bellhaven Senior Living "
                f"(lifetime_revenue={account.lifetime_revenue}, outstanding_ar={account.outstanding_ar}; "
                f"CHOW split not required).{offerings_extra}"
            )
            reasons = [
                f"Wrong parent_id: CRM={account.parent_name or 'NONE'} ({account.parent_id or 'NONE'}) "
                f"-> Bellhaven Senior Living ({bellhaven_parent_id})",
                f"CHOW check: lifetime_revenue={account.lifetime_revenue}, outstanding_ar={account.outstanding_ar} -> direct re-parent allowed",
                *diff_reasons,
            ]
            return None, ProposalDraft(
                dedupe_key=f"reparent:{account.account_id}:{bellhaven_parent_id}",
                proposal_type="reparent_update",
                confidence="high",
                title=f"Re-parent {location.name} ({account.account_id}) to Bellhaven",
                summary=(
                    f"Move from {account.parent_name or 'no parent'} to Bellhaven Senior Living"
                    + (f" and update {', '.join(patch_diffs.keys())}" if patch_diffs else "")
                    + "."
                ),
                target_account_id=account.account_id,
                related_account_id=bellhaven_parent_id,
                website_slug=location.slug,
                proposed_action={
                    "operation": "patch_account",
                    "account_id": account.account_id,
                    "patch_payload": reparent_patch,
                },
                evidence={
                    "match_signals": signals,
                    "reasons": reasons,
                    "website_location": _location_snapshot(location),
                    "crm_account": _account_snapshot(account, contacts),
                },
            )

        # Already under Bellhaven parent.
        if patch_diffs:
            dedupe_hash = _short_payload_hash(patch_diffs)
            patch_with_note = {
                **patch_diffs,
                "note": f"Synced from Bellhaven website ({location.url}): {'; '.join(diff_reasons)}.",
            }
            return None, ProposalDraft(
                dedupe_key=f"update:{account.account_id}:{dedupe_hash}",
                proposal_type="update_fields",
                confidence=diff_confidence,
                title=f"Update {', '.join(patch_diffs.keys())} on {location.name}",
                summary="; ".join(diff_reasons),
                target_account_id=account.account_id,
                related_account_id="",
                website_slug=location.slug,
                proposed_action={
                    "operation": "patch_account",
                    "account_id": account.account_id,
                    "patch_payload": patch_with_note,
                },
                evidence={
                    "match_signals": signals,
                    "reasons": diff_reasons,
                    "website_location": _location_snapshot(location),
                    "crm_account": _account_snapshot(account, contacts),
                },
            )

        return (
            CleanMatch(
                website_slug=location.slug,
                website_name=location.name,
                account_id=account.account_id,
                account_name=account.name,
                match_signals=tuple(signals),
            ),
            None,
        )

    def _build_orphan_proposals(
        self,
        accounts: list[CRMAccount],
        matched_account_ids: set[str],
        bellhaven_parent_id: str,
        contacts_by_account: dict[str, list[CRMContact]],
    ) -> list[ProposalDraft]:
        proposals: list[ProposalDraft] = []

        # Index non-Bellhaven active facility accounts by normalized street+city+state.
        other_by_addr: dict[tuple[str, str, str], list[CRMAccount]] = defaultdict(list)
        for acc in accounts:
            if is_parent_account(acc) or acc.parent_id == bellhaven_parent_id or acc.status != "Active":
                continue
            key = (
                normalize_street(acc.billing_street),
                normalize_text(acc.billing_city),
                normalize_text(acc.billing_state),
            )
            if key[0]:
                other_by_addr[key].append(acc)

        for orphan in sorted(accounts, key=lambda a: a.account_id):
            if (
                orphan.parent_id != bellhaven_parent_id
                or orphan.account_id in matched_account_ids
                or orphan.status != "Active"
                or is_superseded_account(orphan)
            ):
                continue

            orphan_contacts = contacts_by_account.get(orphan.account_id, [])
            addr_key = (
                normalize_street(orphan.billing_street),
                normalize_text(orphan.billing_city),
                normalize_text(orphan.billing_state),
            )
            replacement_candidates = other_by_addr.get(addr_key, [])

            if replacement_candidates and requires_chow(orphan):
                dest = replacement_candidates[0]
                dest_contacts = contacts_by_account.get(dest.account_id, [])
                patch_payload = {
                    "chow_current_account": dest.account_id,
                    "note": (
                        f"Not on Bellhaven website. Active account {dest.account_id} ({dest.name}) "
                        f"exists at the same address under {dest.parent_name or 'another parent'}. "
                        f"Per CHOW billing SOP (lifetime_revenue={orphan.lifetime_revenue}, "
                        f"outstanding_ar={orphan.outstanding_ar}), old account parent_id is preserved "
                        f"and linked via chow_current_account."
                    ),
                }
                proposals.append(
                    ProposalDraft(
                        dedupe_key=f"chow_divestiture:{orphan.account_id}:{dest.account_id}",
                        proposal_type="chow_divestiture",
                        confidence="high",
                        title=f"CHOW divestiture: Link {orphan.name} -> {dest.name}",
                        summary=(
                            f"{orphan.name} is absent from Bellhaven's website while {dest.name} "
                            f"({dest.parent_name}) operates at the same address. Preserve old account "
                            f"(rev={orphan.lifetime_revenue}, ar={orphan.outstanding_ar}) and set chow_current_account."
                        ),
                        target_account_id=orphan.account_id,
                        related_account_id=dest.account_id,
                        website_slug="",
                        proposed_action={
                            "operation": "patch_account",
                            "account_id": orphan.account_id,
                            "patch_payload": patch_payload,
                        },
                        evidence={
                            "orphan_account": _account_snapshot(orphan, orphan_contacts),
                            "successor_account": _account_snapshot(dest, dest_contacts),
                            "chow_trigger": {
                                "lifetime_revenue": orphan.lifetime_revenue,
                                "outstanding_ar": orphan.outstanding_ar,
                            },
                        },
                    )
                )
            elif replacement_candidates:
                dest = replacement_candidates[0]
                dest_contacts = contacts_by_account.get(dest.account_id, [])
                patch_payload = {
                    "status": "Inactive",
                    "note": (
                        f"Not on Bellhaven website; facility now appears under {dest.parent_name or 'another parent'} "
                        f"as {dest.account_id} ({dest.name}). Marked Inactive (no open AR/revenue split required)."
                    ),
                }
                proposals.append(
                    ProposalDraft(
                        dedupe_key=f"orphan:{orphan.account_id}",
                        proposal_type="orphan_review",
                        confidence="medium",
                        title=f"Orphan Bellhaven account: {orphan.name} (found under {dest.parent_name})",
                        summary=(
                            f"Absent from Bellhaven website; matching address found under {dest.parent_name} ({dest.account_id})."
                        ),
                        target_account_id=orphan.account_id,
                        related_account_id=dest.account_id,
                        website_slug="",
                        proposed_action={
                            "operation": "patch_account",
                            "account_id": orphan.account_id,
                            "patch_payload": patch_payload,
                        },
                        evidence={
                            "orphan_account": _account_snapshot(orphan, orphan_contacts),
                            "successor_account": _account_snapshot(dest, dest_contacts),
                        },
                    )
                )
            else:
                patch_payload = {
                    "status": "Needs Review",
                    "note": (
                        "Facility no longer appears on the Bellhaven Senior Living website. "
                        "Verify whether it closed, was divested, or was omitted from the website directory."
                    ),
                }
                proposals.append(
                    ProposalDraft(
                        dedupe_key=f"orphan:{orphan.account_id}",
                        proposal_type="orphan_review",
                        confidence="medium",
                        title=f"Review Bellhaven account missing from website: {orphan.name}",
                        summary=(
                            f"Active CRM account under Bellhaven in {orphan.billing_city}, {orphan.billing_state} "
                            "does not appear on the Bellhaven website."
                        ),
                        target_account_id=orphan.account_id,
                        related_account_id="",
                        website_slug="",
                        proposed_action={
                            "operation": "patch_account",
                            "account_id": orphan.account_id,
                            "patch_payload": patch_payload,
                        },
                        evidence={
                            "orphan_account": _account_snapshot(orphan, orphan_contacts),
                        },
                    )
                )

        return proposals

    def reconcile(
        self,
        locations: list[WebsiteLocation],
        accounts: list[CRMAccount],
        contacts: list[CRMContact],
    ) -> ReconciliationResult:
        """Compare all website locations and CRM accounts to produce clean matches and proposals."""
        bellhaven_parent_id = self._find_bellhaven_parent_id(accounts)
        contacts_by_account: dict[str, list[CRMContact]] = defaultdict(list)
        for contact in contacts:
            contacts_by_account[contact.account_id].append(contact)

        clean_matches: list[CleanMatch] = []
        proposals: list[ProposalDraft] = []
        matched_account_ids: set[str] = set()

        for location in sorted(locations, key=lambda loc: loc.slug):
            matches, near_misses = find_location_matches(location, accounts, contacts_by_account)

            if not matches:
                proposals.append(
                    self._build_create_proposal(location, bellhaven_parent_id, near_misses)
                )
                continue

            for acc, _ in matches:
                matched_account_ids.add(acc.account_id)

            if len(matches) == 1:
                account, signals = matches[0]
            else:
                candidates = [acc for acc, _ in matches]
                signal_map = {acc.account_id: sigs for acc, sigs in matches}
                survivor, losers, rationale = select_surviving_account(
                    location, candidates, bellhaven_parent_id, contacts_by_account
                )
                proposals.extend(
                    self._build_duplicate_proposals(
                        location, survivor, losers, rationale, contacts_by_account
                    )
                )
                account = survivor
                signals = signal_map[survivor.account_id]

            clean_match, proposal = self._evaluate_matched_account(
                location, account, signals, bellhaven_parent_id, contacts_by_account
            )
            if clean_match is not None:
                clean_matches.append(clean_match)
            if proposal is not None:
                proposals.append(proposal)

        proposals.extend(
            self._build_orphan_proposals(
                accounts, matched_account_ids, bellhaven_parent_id, contacts_by_account
            )
        )

        return ReconciliationResult(
            bellhaven_parent_id=bellhaven_parent_id,
            website_count=len(locations),
            crm_accounts_count=len(accounts),
            crm_contacts_count=len(contacts),
            clean_matches=tuple(clean_matches),
            proposals=tuple(proposals),
        )
