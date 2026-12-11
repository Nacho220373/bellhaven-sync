"""Human-in-the-loop approval and CRM write-back orchestration service."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from bellhaven_sync.storage import ReconciliationStore


class ProposalNotFoundError(Exception):
    """Raised when a proposal ID does not exist in the store."""


class ProposalStateError(Exception):
    """Raised when a proposal is not in a reviewable pending state."""


class PreFlightGuardrailError(Exception):
    """Raised when live CRM state drifted and violates billing/safety guardrails."""


class CRMWriterProtocol(Protocol):
    """Protocol for CRM operations executed on explicit approval."""

    def __enter__(self) -> CRMWriterProtocol: ...
    def __exit__(self, *args: object) -> None: ...
    def get_account(self, account_id: str) -> dict[str, Any]: ...
    def create_account(self, payload: dict[str, Any]) -> dict[str, Any]: ...
    def update_account(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]: ...
    def update_contact(self, contact_id: str, payload: dict[str, Any]) -> dict[str, Any]: ...


def _extract_account_id(response_payload: dict[str, Any]) -> str:
    account_id = response_payload.get("account_id")
    if not account_id and isinstance(response_payload.get("data"), dict):
        account_id = response_payload["data"].get("account_id")
    return str(account_id or "").strip()


def _merge_notes(existing_note: str, new_note: str) -> str:
    """Append a new audit note without overwriting existing CRM notes."""
    existing = (existing_note or "").strip()
    incoming = (new_note or "").strip()
    if not existing:
        return incoming
    if not incoming or incoming in existing:
        return existing
    return f"{existing} | {incoming}"


def _before_snapshot(live_account: dict[str, Any]) -> dict[str, Any]:
    """Capture a compact pre-mutation snapshot for full local traceability."""
    return {
        "account_id": live_account.get("account_id", ""),
        "name": live_account.get("name", ""),
        "parent_id": live_account.get("parent_id", ""),
        "parent_name": live_account.get("parent_name", ""),
        "billing_street": live_account.get("billing_street", ""),
        "billing_zip": live_account.get("billing_zip", ""),
        "care_type": live_account.get("care_type", ""),
        "status": live_account.get("status", ""),
        "lifetime_revenue": live_account.get("lifetime_revenue", 0),
        "outstanding_ar": live_account.get("outstanding_ar", 0),
        "chow_current_account": live_account.get("chow_current_account", ""),
        "duplicate_of_account": live_account.get("duplicate_of_account", ""),
        "note": live_account.get("note", ""),
    }


class ApprovalService:
    """Executes approved CRM writes with pre-flight safety checks and full traceability."""

    def __init__(
        self,
        store: ReconciliationStore,
        writer_factory: Callable[[], CRMWriterProtocol],
        sync_runner: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._store = store
        self._writer_factory = writer_factory
        self._sync_runner = sync_runner

    def _require_pending(self, proposal_id: int) -> dict[str, Any]:
        proposal = self._store.get_proposal(proposal_id)
        if proposal is None:
            raise ProposalNotFoundError(f"Proposal #{proposal_id} not found.")
        if proposal["status"] != "pending":
            raise ProposalStateError(
                f"Proposal #{proposal_id} is already '{proposal['status']}' and cannot be decided again."
            )
        return proposal

    def approve_proposal(self, proposal_id: int, decision_note: str = "") -> dict[str, Any]:
        """Approve a pending proposal, run pre-flight checks, write to CRM, and record audit."""
        proposal = self._require_pending(proposal_id)
        action = proposal["proposed_action"]
        operation = action.get("operation", "")

        with self._writer_factory() as writer:
            if operation == "create_account":
                created = writer.create_account(action["create_payload"])
                applied_result: dict[str, Any] = {
                    "operation": "create_account",
                    "account_id": _extract_account_id(created),
                    "before_snapshot": None,
                    "reassigned_contacts": [],
                    "created_account": created,
                }
            elif operation == "patch_account":
                patch_payload = dict(action["patch_payload"])
                if proposal["proposal_type"] == "chow_divestiture" and "parent_id" in patch_payload:
                    raise ValueError(
                        "CHOW SOP violation: parent_id must not be modified on chow_divestiture."
                    )

                account_id = action["account_id"]
                live_account = writer.get_account(account_id)

                live_rev = float(live_account.get("lifetime_revenue") or 0)
                live_ar = float(live_account.get("outstanding_ar") or 0)
                if proposal["proposal_type"] == "reparent_update" and live_rev > 0 and live_ar > 0:
                    raise PreFlightGuardrailError(
                        "Pre-flight billing check failed: account now has both lifetime_revenue > $0 "
                        "and outstanding_ar > $0 in Meridian CRM. Direct re-parent blocked; "
                        "run Sync Pipeline to generate a CHOW-protected proposal."
                    )

                if "note" in patch_payload:
                    patch_payload["note"] = _merge_notes(
                        str(live_account.get("note", "") or ""),
                        str(patch_payload["note"] or ""),
                    )

                reassigned_contacts: list[dict[str, Any]] = []
                for contact_move in action.get("reassign_contacts", []):
                    updated_contact = writer.update_contact(
                        contact_move["contact_id"],
                        {"account_id": contact_move["to_account_id"]},
                    )
                    reassigned_contacts.append(
                        {
                            "contact_id": contact_move["contact_id"],
                            "name": contact_move.get("name", ""),
                            "title": contact_move.get("title", ""),
                            "from_account_id": contact_move["from_account_id"],
                            "to_account_id": contact_move["to_account_id"],
                            "updated_contact": updated_contact,
                        }
                    )

                updated = writer.update_account(account_id, patch_payload)
                applied_result = {
                    "operation": "patch_account",
                    "account_id": account_id,
                    "before_snapshot": _before_snapshot(live_account),
                    "reassigned_contacts": reassigned_contacts,
                    "updated_account": updated,
                }
            elif operation == "chow_create_and_link":
                old_patch = dict(action["old_account_patch"])
                if "parent_id" in old_patch:
                    raise ValueError(
                        "CHOW SOP violation: parent_id must not be modified on the legacy account."
                    )

                old_account_id = action["old_account_id"]
                live_old = writer.get_account(old_account_id)

                created = writer.create_account(action["create_payload"])
                new_account_id = _extract_account_id(created)
                if not new_account_id:
                    raise RuntimeError(
                        "CHOW create succeeded but did not return an account_id for linking."
                    )

                old_patch["chow_current_account"] = new_account_id
                note_text = str(old_patch.get("note", "") or "")
                suffix = f" (New account ID: {new_account_id})"
                if f"New account ID: {new_account_id}" not in note_text:
                    note_text = f"{note_text}{suffix}".strip()
                old_patch["note"] = _merge_notes(
                    str(live_old.get("note", "") or ""),
                    note_text,
                )

                updated_old = writer.update_account(old_account_id, old_patch)
                applied_result = {
                    "operation": "chow_create_and_link",
                    "new_account_id": new_account_id,
                    "old_account_id": old_account_id,
                    "before_snapshot": _before_snapshot(live_old),
                    "reassigned_contacts": [],
                    "created_account": created,
                    "updated_old_account": updated_old,
                }
            else:
                raise ValueError(f"Unsupported proposal operation: {operation!r}")

        self._store.set_decision(
            proposal_id,
            status="applied",
            decision_note=decision_note.strip(),
            applied_result=applied_result,
        )
        updated_proposal = self._store.get_proposal(proposal_id)
        assert updated_proposal is not None
        return updated_proposal

    def reject_proposal(self, proposal_id: int, decision_note: str = "") -> dict[str, Any]:
        """Reject a pending proposal locally without making any CRM API call."""
        self._require_pending(proposal_id)
        self._store.set_decision(
            proposal_id,
            status="rejected",
            decision_note=decision_note.strip(),
        )
        updated_proposal = self._store.get_proposal(proposal_id)
        assert updated_proposal is not None
        return updated_proposal

    def run_sync(self) -> dict[str, Any]:
        """Run a read-only scrape/CRM fetch + idempotent local reconciliation."""
        if self._sync_runner is None:
            raise RuntimeError("Sync runner is not configured.")
        return self._sync_runner()
