"""SQLite store for sync runs, clean match audits, and idempotent review proposals."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from bellhaven_sync.models import ReconciliationResult

DECIDED_STATUSES = {"approved", "rejected", "applied"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


class ReconciliationStore:
    """Persists reconciliation results and human review decisions in SQLite."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sync_runs (
                    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TEXT NOT NULL,
                    website_count INTEGER NOT NULL,
                    crm_accounts_count INTEGER NOT NULL,
                    crm_contacts_count INTEGER NOT NULL,
                    clean_matches_count INTEGER NOT NULL,
                    proposals_created INTEGER NOT NULL,
                    proposals_already_pending INTEGER NOT NULL,
                    proposals_skipped_decided INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS proposals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedupe_key TEXT NOT NULL UNIQUE,
                    proposal_type TEXT NOT NULL,
                    confidence TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    target_account_id TEXT NOT NULL,
                    related_account_id TEXT NOT NULL,
                    website_slug TEXT NOT NULL,
                    proposed_action_json TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    first_run_id INTEGER NOT NULL,
                    last_run_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    decided_at TEXT NOT NULL DEFAULT '',
                    decision_note TEXT NOT NULL DEFAULT '',
                    applied_result_json TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS match_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    website_slug TEXT NOT NULL,
                    website_name TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    account_name TEXT NOT NULL,
                    match_signals_json TEXT NOT NULL
                );
                """
            )

    def record_reconciliation(self, result: ReconciliationResult) -> dict[str, Any]:
        """Persist a reconciliation run idempotently.

        Proposals whose `dedupe_key` already has status in `('approved', 'rejected', 'applied')`
        are never re-proposed or overwritten.
        """
        now = _utc_now()
        created = 0
        already_pending = 0
        skipped_decided = 0

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO sync_runs (
                    started_at, website_count, crm_accounts_count, crm_contacts_count,
                    clean_matches_count, proposals_created, proposals_already_pending,
                    proposals_skipped_decided
                ) VALUES (?, ?, ?, ?, ?, 0, 0, 0)
                """,
                (
                    now,
                    result.website_count,
                    result.crm_accounts_count,
                    result.crm_contacts_count,
                    len(result.clean_matches),
                ),
            )
            run_id = int(cursor.lastrowid)

            for prop in result.proposals:
                existing = conn.execute(
                    "SELECT id, status FROM proposals WHERE dedupe_key = ?",
                    (prop.dedupe_key,),
                ).fetchone()

                action_json = json.dumps(prop.proposed_action, ensure_ascii=False, sort_keys=True)
                evidence_json = json.dumps(prop.evidence, ensure_ascii=False, sort_keys=True)

                if existing is not None:
                    if existing["status"] in DECIDED_STATUSES:
                        skipped_decided += 1
                        continue
                    conn.execute(
                        """
                        UPDATE proposals
                        SET proposal_type = ?, confidence = ?, title = ?, summary = ?,
                            target_account_id = ?, related_account_id = ?, website_slug = ?,
                            proposed_action_json = ?, evidence_json = ?, last_run_id = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            prop.proposal_type,
                            prop.confidence,
                            prop.title,
                            prop.summary,
                            prop.target_account_id,
                            prop.related_account_id,
                            prop.website_slug,
                            action_json,
                            evidence_json,
                            run_id,
                            now,
                            existing["id"],
                        ),
                    )
                    already_pending += 1
                else:
                    conn.execute(
                        """
                        INSERT INTO proposals (
                            dedupe_key, proposal_type, confidence, status, title, summary,
                            target_account_id, related_account_id, website_slug,
                            proposed_action_json, evidence_json, first_run_id, last_run_id,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            prop.dedupe_key,
                            prop.proposal_type,
                            prop.confidence,
                            prop.title,
                            prop.summary,
                            prop.target_account_id,
                            prop.related_account_id,
                            prop.website_slug,
                            action_json,
                            evidence_json,
                            run_id,
                            run_id,
                            now,
                            now,
                        ),
                    )
                    created += 1

            conn.execute("DELETE FROM match_audit")
            for match in result.clean_matches:
                conn.execute(
                    """
                    INSERT INTO match_audit (
                        run_id, website_slug, website_name, account_id, account_name, match_signals_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        match.website_slug,
                        match.website_name,
                        match.account_id,
                        match.account_name,
                        json.dumps(list(match.match_signals), ensure_ascii=False),
                    ),
                )

            conn.execute(
                """
                UPDATE sync_runs
                SET proposals_created = ?, proposals_already_pending = ?, proposals_skipped_decided = ?
                WHERE run_id = ?
                """,
                (created, already_pending, skipped_decided, run_id),
            )

        return {
            "run_id": run_id,
            "started_at": now,
            "website_count": result.website_count,
            "crm_accounts_count": result.crm_accounts_count,
            "crm_contacts_count": result.crm_contacts_count,
            "clean_matches": len(result.clean_matches),
            "proposals_created": created,
            "proposals_already_pending": already_pending,
            "proposals_skipped_decided": skipped_decided,
        }

    def _deserialize_proposal(self, row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["proposed_action"] = json.loads(data.pop("proposed_action_json"))
        data["evidence"] = json.loads(data.pop("evidence_json"))
        applied_raw = data.pop("applied_result_json")
        data["applied_result"] = json.loads(applied_raw) if applied_raw else None
        return data

    def list_proposals(self, status: str | None = None) -> list[dict[str, Any]]:
        """List stored proposals, optionally filtered by status."""
        with self._connect() as conn:
            if status and status != "all":
                rows = conn.execute(
                    "SELECT * FROM proposals WHERE status = ? ORDER BY id ASC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM proposals ORDER BY id ASC").fetchall()
        return [self._deserialize_proposal(r) for r in rows]

    def get_proposal(self, proposal_id: int) -> dict[str, Any] | None:
        """Return a single proposal by primary key ID, or None if not found."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
        return self._deserialize_proposal(row) if row is not None else None

    def list_clean_matches(self) -> list[dict[str, Any]]:
        """Return clean matches recorded on the latest run."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM match_audit ORDER BY website_slug ASC").fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["match_signals"] = json.loads(item.pop("match_signals_json"))
            out.append(item)
        return out

    def get_latest_run(self) -> dict[str, Any] | None:
        """Return metadata for the most recent reconciliation run."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sync_runs ORDER BY run_id DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row is not None else None

    def list_runs(self, limit: int = 25) -> list[dict[str, Any]]:
        """Return recent reconciliation runs ordered newest-first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sync_runs ORDER BY run_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_decision(
        self,
        proposal_id: int,
        status: str,
        decision_note: str = "",
        applied_result: dict[str, Any] | None = None,
    ) -> None:
        """Record a reviewer decision (`approved`, `rejected`, or `applied`)."""
        if status not in DECIDED_STATUSES:
            raise ValueError(f"Invalid decision status: {status!r}")
        now = _utc_now()
        applied_json = (
            json.dumps(applied_result, ensure_ascii=False) if applied_result is not None else ""
        )
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE proposals
                SET status = ?, decided_at = ?, updated_at = ?,
                    decision_note = ?, applied_result_json = ?
                WHERE id = ?
                """,
                (status, now, now, decision_note, applied_json, proposal_id),
            )
            if cur.rowcount == 0:
                raise ValueError(f"Proposal {proposal_id} not found.")
