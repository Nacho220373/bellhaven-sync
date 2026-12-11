"""Flask application exposing the local Review App UI and thin JSON API."""

from __future__ import annotations

import csv
import io
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
from flask import Flask, Response, jsonify, request, send_from_directory

from bellhaven_sync.services import (
    ApprovalService,
    PreFlightGuardrailError,
    ProposalNotFoundError,
    ProposalStateError,
    build_clean_match_review_view,
    build_proposal_review_view,
)
from bellhaven_sync.storage import ReconciliationStore

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _present_proposal(proposal: dict[str, Any]) -> dict[str, Any]:
    return {**proposal, "review_view": build_proposal_review_view(proposal)}


def _present_clean_match(match: dict[str, Any]) -> dict[str, Any]:
    return {**match, "review_view": build_clean_match_review_view(match)}


def create_app(
    store: ReconciliationStore,
    approval_service: ApprovalService,
    crm_browser_base_url: str = "",
) -> Flask:
    """Create the Flask Review App with injected storage and approval service."""
    app = Flask(
        __name__,
        static_folder=str(STATIC_DIR),
        static_url_path="/static",
    )

    @app.get("/")
    def index() -> Any:
        return send_from_directory(STATIC_DIR, "index.html")

    @app.get("/favicon.ico")
    def favicon() -> Response:
        return Response(status=204)

    @app.get("/api/overview")
    def api_overview() -> Any:
        all_proposals = store.list_proposals(status="all")
        status_counts = Counter(p["status"] for p in all_proposals)
        type_counts = Counter(p["proposal_type"] for p in all_proposals)
        clean_matches = store.list_clean_matches()
        latest_run = store.get_latest_run()

        return jsonify(
            {
                "counts": {
                    "pending": status_counts.get("pending", 0),
                    "applied": status_counts.get("applied", 0),
                    "rejected": status_counts.get("rejected", 0),
                    "total": len(all_proposals),
                    "clean_matches": len(clean_matches),
                },
                "by_type": dict(sorted(type_counts.items())),
                "clean_matches_count": len(clean_matches),
                "latest_run": latest_run,
                "crm_browser_base_url": crm_browser_base_url,
            }
        )

    @app.get("/api/proposals")
    def api_list_proposals() -> Any:
        status = request.args.get("status", "all").strip().lower()
        proposal_type = request.args.get("proposal_type", "").strip()
        proposals = store.list_proposals(status=status if status else "all")
        if proposal_type and proposal_type != "all":
            proposals = [p for p in proposals if p["proposal_type"] == proposal_type]
        return jsonify({"proposals": [_present_proposal(p) for p in proposals]})

    @app.get("/api/proposals/<int:proposal_id>")
    def api_get_proposal(proposal_id: int) -> Any:
        proposal = store.get_proposal(proposal_id)
        if proposal is None:
            return jsonify({"error": f"Proposal #{proposal_id} not found."}), 404
        return jsonify({"proposal": _present_proposal(proposal)})

    @app.post("/api/proposals/<int:proposal_id>/approve")
    def api_approve_proposal(proposal_id: int) -> Any:
        body = request.get_json(silent=True) or {}
        decision_note = str(body.get("decision_note", "") or "")
        try:
            updated = approval_service.approve_proposal(proposal_id, decision_note=decision_note)
        except ProposalNotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        except (ProposalStateError, PreFlightGuardrailError) as exc:
            return jsonify({"error": str(exc)}), 409
        except httpx.HTTPError as exc:
            return jsonify({"error": f"CRM API write failed: {exc}"}), 502
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": f"Failed to apply proposal: {exc}"}), 502
        return jsonify({"proposal": _present_proposal(updated)})

    @app.post("/api/proposals/<int:proposal_id>/reject")
    def api_reject_proposal(proposal_id: int) -> Any:
        body = request.get_json(silent=True) or {}
        decision_note = str(body.get("decision_note", "") or "")
        try:
            updated = approval_service.reject_proposal(proposal_id, decision_note=decision_note)
        except ProposalNotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        except ProposalStateError as exc:
            return jsonify({"error": str(exc)}), 409
        return jsonify({"proposal": _present_proposal(updated)})

    @app.get("/api/clean-matches")
    def api_clean_matches() -> Any:
        matches = store.list_clean_matches()
        return jsonify({"clean_matches": [_present_clean_match(m) for m in matches]})

    @app.get("/api/audit-log")
    def api_audit_log() -> Any:
        runs = store.list_runs()
        all_proposals = store.list_proposals(status="all")
        decided = [
            _present_proposal(p)
            for p in all_proposals
            if p["status"] in {"applied", "rejected", "approved"}
        ]
        decided.sort(key=lambda p: p.get("decided_at") or p.get("updated_at") or "", reverse=True)
        return jsonify({"runs": runs, "decisions": decided})

    @app.get("/api/audit-log/export.csv")
    def api_export_audit_csv() -> Response:
        all_proposals = store.list_proposals(status="all")
        decided = [
            _present_proposal(p)
            for p in all_proposals
            if p["status"] in {"applied", "rejected", "approved"}
        ]
        decided.sort(key=lambda p: p.get("decided_at") or p.get("updated_at") or "", reverse=True)

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "proposal_id",
                "status",
                "category",
                "title",
                "target_account_id",
                "resulting_account_id",
                "reassigned_contacts_count",
                "decided_at",
                "reviewer_note",
                "dedupe_key",
            ]
        )
        for item in decided:
            rv = item.get("review_view") or {}
            applied = item.get("applied_result") or {}
            result_id = (
                applied.get("new_account_id")
                or applied.get("account_id")
                or item.get("target_account_id")
                or ""
            )
            reassigned = applied.get("reassigned_contacts") or []
            writer.writerow(
                [
                    item["id"],
                    item["status"],
                    rv.get("category_label", item["proposal_type"]),
                    rv.get("display_title", item["title"]),
                    item.get("target_account_id", ""),
                    result_id,
                    len(reassigned),
                    item.get("decided_at") or item.get("updated_at") or "",
                    item.get("decision_note", ""),
                    item.get("dedupe_key", ""),
                ]
            )

        return Response(
            buf.getvalue(),
            status=200,
            mimetype="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="bellhaven-audit-log.csv"'
            },
        )

    @app.post("/api/sync")
    def api_sync() -> Any:
        try:
            stats = approval_service.run_sync()
        except httpx.HTTPError as exc:
            return jsonify({"error": f"Sync pipeline network error: {exc}"}), 502
        except Exception as exc:
            return jsonify({"error": f"Sync pipeline failed: {exc}"}), 500
        return jsonify({"run": stats})

    return app
