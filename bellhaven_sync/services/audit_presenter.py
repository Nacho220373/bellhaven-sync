"""Pure plain-English presentation & reasoning audit builder for non-technical reviewers."""

from __future__ import annotations

from typing import Any

CATEGORY_META: dict[str, dict[str, str]] = {
    "create_account": {
        "label": "New Facility to Add",
        "short_action": "Creates 1 new Bellhaven account",
    },
    "chow_reparent": {
        "label": "Ownership Change (Billing Protected)",
        "short_action": "Creates new account & links old record",
    },
    "chow_divestiture": {
        "label": "Facility Sold (Billing Protected)",
        "short_action": "Links old record to new owner (no re-parent)",
    },
    "reparent_update": {
        "label": "Move Under Bellhaven",
        "short_action": "Updates parent company directly",
    },
    "mark_duplicate": {
        "label": "Duplicate Record to Retire",
        "short_action": "Marks duplicate Inactive & links to keeper",
    },
    "update_fields": {
        "label": "Update Facility Details",
        "short_action": "Corrects outdated CRM fields",
    },
    "orphan_review": {
        "label": "Missing from Website",
        "short_action": "Flags CRM account for manual verification",
    },
}

SIGNAL_TRANSLATIONS: dict[str, tuple[str, str]] = {
    "exact_normalized_address": (
        "pass",
        "Exact street address, city, and state match between Bellhaven website and Meridian CRM.",
    ),
    "po_box_city_state_corroborated": (
        "warn",
        "Matched by facility name, phone, and Administrator in the same city/state (CRM currently stores a P.O. Box instead of a street address).",
    ),
    "admin_contact_match": (
        "pass",
        "Same Administrator name appears on the website and in CRM contacts.",
    ),
    "exact_phone": (
        "pass",
        "Same phone number appears on the website and on the CRM account.",
    ),
    "exact_zip": (
        "pass",
        "Exact 5-digit ZIP code match.",
    ),
    "exact_name": (
        "pass",
        "Exact facility name match.",
    ),
}

FIELD_LABELS: dict[str, str] = {
    "name": "Facility Name",
    "parent_id": "Parent Company",
    "billing_street": "Street Address",
    "billing_city": "City",
    "billing_state": "State",
    "billing_zip": "ZIP Code",
    "care_type": "Care Type",
    "status": "Account Status",
    "phone": "Phone",
    "duplicate_of_account": "Duplicate Of (Keeper)",
    "chow_current_account": "CHOW Successor Account",
    "note": "CRM Audit Note",
}


def _fmt_money(amount: float | int) -> str:
    return f"${float(amount or 0):,.0f}"


def _build_billing_check(proposal_type: str, evidence: dict[str, Any]) -> dict[str, Any] | None:
    if proposal_type not in {
        "chow_reparent",
        "chow_divestiture",
        "reparent_update",
        "mark_duplicate",
        "orphan_review",
    }:
        return None

    acc = (
        evidence.get("crm_account")
        or evidence.get("losing_account")
        or evidence.get("orphan_account")
        or {}
    )
    rev = float(acc.get("lifetime_revenue") or 0)
    ar = float(acc.get("outstanding_ar") or 0)
    protected = rev > 0 and ar > 0

    if protected:
        explanation = (
            f"This account has both past revenue ({_fmt_money(rev)}) AND an unpaid balance "
            f"({_fmt_money(ar)}). Billing policy forbids changing its parent company directly, "
            "so the legacy record must stay intact and link via CHOW Successor."
        )
        status_label = "Billing Protected (CHOW Required)"
    elif rev > 0 and ar == 0:
        explanation = (
            f"Past revenue is {_fmt_money(rev)}, but Outstanding Balance (AR) is $0. "
            "Because there is no open AR, updating this record directly is safe."
        )
        status_label = "Safe for Direct Update (AR is $0)"
    else:
        explanation = (
            "Lifetime Revenue is $0 and Outstanding Balance (AR) is $0. "
            "No billing history needs to be split, so a direct update is safe."
        )
        status_label = "Safe for Direct Update"

    return {
        "lifetime_revenue": rev,
        "outstanding_ar": ar,
        "protected": protected,
        "status_label": status_label,
        "explanation": explanation,
    }


def _translate_signals(signals: list[str]) -> list[dict[str, str]]:
    steps: list[dict[str, str]] = []
    for sig in signals:
        if sig in SIGNAL_TRANSLATIONS:
            status, detail = SIGNAL_TRANSLATIONS[sig]
            steps.append({"status": status, "step": "Identity Check", "detail": detail})
    return steps


def _build_changes_table(
    proposal_type: str,
    action: dict[str, Any],
    evidence: dict[str, Any],
) -> list[dict[str, Any]]:
    operation = action.get("operation", "")
    rows: list[dict[str, Any]] = []

    if operation == "create_account":
        payload = action.get("create_payload", {})
        rows.append(
            {
                "field": "Facility Name",
                "before": "No CRM record exists",
                "after": payload.get("name", ""),
                "highlight": True,
            }
        )
        rows.append(
            {
                "field": "Parent Company",
                "before": "—",
                "after": "Bellhaven Senior Living (Parent Account)",
                "highlight": True,
            }
        )
        rows.append(
            {
                "field": "Address",
                "before": "—",
                "after": f"{payload.get('billing_street', '')}, {payload.get('billing_city', '')}, {payload.get('billing_state', '')} {payload.get('billing_zip', '')}",
                "highlight": True,
            }
        )
        rows.append(
            {
                "field": "Care Type & Status",
                "before": "—",
                "after": f"{payload.get('care_type', '')} · {payload.get('status', 'Active')}",
                "highlight": False,
            }
        )
        rows.append(
            {
                "field": "Phone",
                "before": "—",
                "after": payload.get("phone", ""),
                "highlight": False,
            }
        )
        return rows

    if operation == "chow_create_and_link":
        old_acc = evidence.get("crm_account", {})
        create_payload = action.get("create_payload", {})
        rows.append(
            {
                "field": "Legacy Account Parent",
                "before": old_acc.get("parent_name") or "Prior Parent",
                "after": f"{old_acc.get('parent_name') or 'Prior Parent'} (UNCHANGED — protected)",
                "highlight": False,
            }
        )
        rows.append(
            {
                "field": "Legacy Account CHOW Link",
                "before": "Empty",
                "after": "Links to newly created Bellhaven account ID",
                "highlight": True,
            }
        )
        rows.append(
            {
                "field": "New Bellhaven Account",
                "before": "Will be created on approval",
                "after": f"{create_payload.get('name', '')} under Bellhaven Senior Living",
                "highlight": True,
            }
        )
        return rows

    # patch_account
    patch = action.get("patch_payload", {})
    before_acc = (
        evidence.get("crm_account")
        or evidence.get("losing_account")
        or evidence.get("orphan_account")
        or {}
    )
    successor = evidence.get("successor_account") or {}
    survivor = evidence.get("surviving_account") or {}

    before_map = {
        "name": before_acc.get("name") or "—",
        "parent_id": before_acc.get("parent_name") or "No Parent Assigned",
        "billing_street": str(before_acc.get("address", "")).split(",")[0].strip() or "—",
        "billing_zip": str(before_acc.get("address", "")).split()[-1] if before_acc.get("address") else "—",
        "care_type": before_acc.get("care_type") or "—",
        "status": before_acc.get("status") or "—",
        "duplicate_of_account": "Not linked",
        "chow_current_account": "Empty",
        "note": "Empty",
    }

    for key, new_val in patch.items():
        if key == "note":
            continue
        display_after = str(new_val)
        if key == "parent_id":
            display_after = f"Bellhaven Senior Living ({new_val})"
        elif key == "duplicate_of_account" and survivor:
            display_after = f"{survivor.get('name', '')} ({new_val})"
        elif key == "chow_current_account" and successor:
            display_after = f"{successor.get('name', '')} ({new_val})"

        rows.append(
            {
                "field": FIELD_LABELS.get(key, key),
                "before": before_map.get(key, "—"),
                "after": display_after,
                "highlight": True,
            }
        )

    for contact_move in action.get("reassign_contacts", []):
        rows.append(
            {
                "field": "Reassign Active Contact",
                "before": f"{contact_move.get('name', '')} ({contact_move.get('title', '')}) on retiring duplicate",
                "after": f"Moved to {survivor.get('name', contact_move['to_account_id'])} ({contact_move['to_account_id']})",
                "highlight": True,
            }
        )

    if "note" in patch:
        rows.append(
            {
                "field": "Audit Note Added",
                "before": "Empty",
                "after": str(patch["note"]),
                "highlight": False,
            }
        )
    return rows


def _build_reasoning_steps(
    proposal_type: str,
    evidence: dict[str, Any],
    billing_check: dict[str, Any] | None,
) -> list[dict[str, str]]:
    steps: list[dict[str, str]] = []
    signals = evidence.get("match_signals") or []
    near_misses = evidence.get("near_misses") or []

    if proposal_type == "create_account":
        loc = evidence.get("website_location", {})
        steps.append(
            {
                "status": "info",
                "step": "Website Listing Found",
                "detail": f"Found active community '{loc.get('name', '')}' at {loc.get('address', '')} on the Bellhaven website.",
            }
        )
        steps.append(
            {
                "status": "pass",
                "step": "CRM Search Completed",
                "detail": "No active or inactive CRM account exists at this street address, city, and state.",
            }
        )
        if near_misses:
            steps.append(
                {
                    "status": "warn",
                    "step": "Lookalike Records Checked & Ruled Out",
                    "detail": f"Found {len(near_misses)} similar-sounding facility in CRM with a different address/state — verified it is NOT the same building.",
                }
            )
        steps.append(
            {
                "status": "action",
                "step": "Recommended Action",
                "detail": "Create a new Active account under Bellhaven Senior Living.",
            }
        )
        return steps

    if proposal_type == "mark_duplicate":
        loser = evidence.get("losing_account", {})
        survivor = evidence.get("surviving_account", {})
        steps.append(
            {
                "status": "pass",
                "step": "Duplicate Address Confirmed",
                "detail": f"'{loser.get('name', '')}' and '{survivor.get('name', '')}' share the exact same physical street address.",
            }
        )
        for reason in evidence.get("selection_rationale", []):
            steps.append({"status": "info", "step": "Why We Keep the Winner", "detail": reason})
        for warning in evidence.get("warnings", []):
            status = "pass" if "will be reassigned" in warning else "warn"
            step_label = "Zero Contact Loss" if status == "pass" else "Reviewer Attention"
            steps.append({"status": status, "step": step_label, "detail": warning})
        steps.append(
            {
                "status": "action",
                "step": "Recommended Action",
                "detail": "Meridian CRM cannot delete or merge records. Reassign any active contacts, mark the extra copy Inactive, and link it to the surviving account.",
            }
        )
        return steps

    if proposal_type == "chow_reparent":
        acc = evidence.get("crm_account", {})
        steps.extend(_translate_signals(signals))
        steps.append(
            {
                "status": "warn",
                "step": "Wrong Parent Company Detected",
                "detail": f"Currently listed under '{acc.get('parent_name') or 'No Parent'}' instead of Bellhaven Senior Living.",
            }
        )
        if billing_check:
            steps.append(
                {
                    "status": "warn",
                    "step": "Billing Protection Rule Triggered",
                    "detail": billing_check["explanation"],
                }
            )
        steps.append(
            {
                "status": "action",
                "step": "Two-Step Safe Execution",
                "detail": "Step 1 creates a fresh account under Bellhaven Senior Living. Step 2 leaves the old account untouched under its old parent and sets CHOW Successor to the new ID.",
            }
        )
        return steps

    if proposal_type == "chow_divestiture":
        orphan = evidence.get("orphan_account", {})
        succ = evidence.get("successor_account", {})
        steps.append(
            {
                "status": "warn",
                "step": "Removed from Bellhaven Website",
                "detail": f"'{orphan.get('name', '')}' is under Bellhaven in CRM but is no longer listed on Bellhaven's public directory.",
            }
        )
        steps.append(
            {
                "status": "pass",
                "step": "New Operator Found at Same Address",
                "detail": f"Active account '{succ.get('name', '')}' under '{succ.get('parent_name', '')}' operates at the exact same address.",
            }
        )
        if billing_check:
            steps.append(
                {
                    "status": "warn",
                    "step": "Billing Protection Rule Triggered",
                    "detail": billing_check["explanation"],
                }
            )
        steps.append(
            {
                "status": "action",
                "step": "Recommended Action",
                "detail": "Preserve the old Bellhaven account and link CHOW Successor to the new operator's account.",
            }
        )
        return steps

    if proposal_type == "reparent_update":
        acc = evidence.get("crm_account", {})
        steps.extend(_translate_signals(signals))
        steps.append(
            {
                "status": "warn",
                "step": "Wrong Parent Company Detected",
                "detail": f"Currently listed under '{acc.get('parent_name') or 'No Parent'}' instead of Bellhaven Senior Living.",
            }
        )
        if billing_check:
            steps.append(
                {
                    "status": "pass",
                    "step": "Billing Safety Check Passed (+ Live Pre-Flight Check)",
                    "detail": (
                        f"{billing_check['explanation']} A live CRM check also re-verifies this "
                        "right before saving on approval."
                    ),
                }
            )
        for reason in evidence.get("reasons", []):
            if "Wrong parent_id" not in reason and "CHOW check" not in reason:
                steps.append({"status": "info", "step": "Additional Field Sync", "detail": reason})
        return steps

    if proposal_type == "update_fields":
        steps.extend(_translate_signals(signals))
        for reason in evidence.get("reasons", []):
            steps.append({"status": "warn", "step": "Field Mismatch Found", "detail": reason})
        steps.append(
            {
                "status": "action",
                "step": "Recommended Action",
                "detail": "Update the outdated CRM field(s) to match the official Bellhaven website.",
            }
        )
        return steps

    # orphan_review
    orphan = evidence.get("orphan_account", {})
    steps.append(
        {
            "status": "warn",
            "step": "Not Found on Website",
            "detail": f"'{orphan.get('name', '')}' is Active under Bellhaven in CRM but does not appear anywhere on the Bellhaven website.",
        }
    )
    steps.append(
        {
            "status": "info",
            "step": "No Replacement Operator Found",
            "detail": "No other active CRM account exists at this address under a competing parent company.",
        }
    )
    steps.append(
        {
            "status": "action",
            "step": "Recommended Action",
            "detail": "Set status to 'Needs Review' with an audit note so the account team can confirm if it closed or was sold.",
        }
    )
    return steps


def _clean_display_title(proposal: dict[str, Any]) -> str:
    ev = proposal.get("evidence", {})
    ptype = proposal.get("proposal_type", "")
    loc_name = (ev.get("website_location") or {}).get("name", "")
    if ptype == "create_account" and loc_name:
        return f"Add {loc_name}"
    if ptype == "chow_reparent" and loc_name:
        return f"CHOW Move: {loc_name}"
    if ptype == "chow_divestiture":
        orphan_name = (ev.get("orphan_account") or {}).get("name", "")
        succ_name = (ev.get("successor_account") or {}).get("name", "")
        if orphan_name and succ_name:
            return f"CHOW Sale: {orphan_name} → {succ_name}"
    if ptype == "mark_duplicate":
        loser_name = (ev.get("losing_account") or {}).get("name", "")
        return f"Retire Duplicate: {loser_name}" if loser_name else proposal["title"]
    if ptype == "reparent_update" and loc_name:
        return f"Move to Bellhaven: {loc_name}"
    if ptype == "update_fields" and loc_name:
        return f"Update Details: {loc_name}"
    if ptype == "orphan_review":
        orphan_name = (ev.get("orphan_account") or {}).get("name", "")
        return f"Verify Missing Facility: {orphan_name}" if orphan_name else proposal["title"]
    return proposal["title"]


def build_proposal_review_view(proposal: dict[str, Any]) -> dict[str, Any]:
    """Build a plain-English review and reasoning audit view for a proposal."""
    ptype = proposal["proposal_type"]
    meta = CATEGORY_META.get(ptype, {"label": ptype, "short_action": ""})
    evidence = proposal.get("evidence", {})
    action = proposal.get("proposed_action", {})

    billing_check = _build_billing_check(ptype, evidence)
    reasoning_steps = _build_reasoning_steps(ptype, evidence, billing_check)
    changes_table = _build_changes_table(ptype, action, evidence)

    action_steps: list[dict[str, str]] = []
    if ptype == "chow_reparent":
        old_acc = evidence.get("crm_account", {})
        create_payload = action.get("create_payload", {})
        action_steps = [
            {
                "step": "Step 1: Create New Account",
                "detail": f"Create '{create_payload.get('name', '')}' under Bellhaven Senior Living.",
            },
            {
                "step": "Step 2: Preserve & Link Old Account",
                "detail": (
                    f"Keep '{old_acc.get('name', '')}' under '{old_acc.get('parent_name') or 'Prior Parent'}' "
                    "and set CHOW Successor to the new account ID."
                ),
            },
        ]

    plain_impact_map = {
        "create_account": "Adds a brand-new Active facility account under Bellhaven Senior Living.",
        "chow_reparent": "Protects billing history by creating a new Bellhaven account and linking the old record without changing its parent.",
        "chow_divestiture": "Protects billing history by linking this former Bellhaven facility to its new operator without changing its parent.",
        "reparent_update": "Moves the existing facility directly under Bellhaven Senior Living and refreshes outdated fields.",
        "mark_duplicate": "Marks this extra duplicate record Inactive and points it to the surviving facility account.",
        "update_fields": "Updates outdated CRM fields on the existing Bellhaven facility to match the website.",
        "orphan_review": "Marks the account 'Needs Review' and records why it is missing from the website.",
    }

    return {
        "category_label": meta["label"],
        "short_action": meta["short_action"],
        "display_title": _clean_display_title(proposal),
        "plain_impact": plain_impact_map.get(ptype, proposal["summary"]),
        "confidence_label": "High Confidence" if proposal["confidence"] == "high" else "Needs Your Judgment",
        "billing_check": billing_check,
        "reasoning_steps": reasoning_steps,
        "changes_table": changes_table,
        "action_steps": action_steps,
        "lookalikes_ruled_out": evidence.get("near_misses", []),
    }


def build_clean_match_review_view(match: dict[str, Any]) -> dict[str, Any]:
    """Build a plain-English reasoning summary explaining why a clean match requires no changes."""
    signals = match.get("match_signals") or []
    reasoning = _translate_signals(signals)
    reasoning.append(
        {
            "status": "pass",
            "step": "Parent & Key Fields Verified",
            "detail": "Already linked to Bellhaven Senior Living with matching name, physical address, ZIP code, compatible care type, and Active status.",
        }
    )
    return {
        "status_label": "Already Accurate — No Action Needed",
        "reasoning_steps": reasoning,
    }
