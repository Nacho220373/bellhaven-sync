# Bellhaven Sync

Reconciliation pipeline and human-in-the-loop Review Desk for syncing Bellhaven Senior Living community listings with Meridian CRM sandbox accounts.

## Architecture (Separation of Concerns)

- `bellhaven_sync/config.py`: Environment configuration (`load_settings`).
- `bellhaven_sync/models.py`: Pure domain models (`WebsiteLocation`, `CRMAccount`, `CRMContact`, `CleanMatch`, `ProposalDraft`, `ReconciliationResult`).
- `bellhaven_sync/scraper/`:
  - `parser.py`: Pure HTML parsing functions (no network I/O).
  - `client.py`: `BellhavenScraper` crawling `/` (featured links), `/about`, paginated `/communities`, and `/communities/<slug>` detail pages.
- `bellhaven_sync/crm/`:
  - `client.py`: `MeridianCRMReadClient` (strictly read-only `GET` operations).
  - `writer.py`: `MeridianCRMWriteClient` (`GET /accounts/{id}`, `POST /accounts`, `PATCH /accounts/{id}`, `PATCH /contacts/{id}` used only on explicit approval).
- `bellhaven_sync/matching/`:
  - `normalizer.py`: Pure address/text/phone normalization, care-type mapping, and CHOW rule check.
  - `scorer.py`: Physical-address & P.O. Box matching, decoy detection, and deterministic duplicate survivor selection.
  - `engine.py`: `ReconciliationEngine` classifying clean matches, creations, updates, duplicates, CHOW splits/divestitures, and orphans.
- `bellhaven_sync/storage/store.py`: `ReconciliationStore` persisting runs, match audits, and idempotent review proposals in SQLite (`data/bellhaven_sync.db`).
- `bellhaven_sync/services/`:
  - `approval_service.py`: `ApprovalService` enforcing pending-state checks, live pre-flight CHOW drift checks, zero-loss contact reassignment, note preservation, and `before_snapshot` capture.
  - `audit_presenter.py`: Pure plain-English reasoning audit and Before → After diff builder for non-technical reviewers.
- `bellhaven_sync/review_app/`: Thin Flask API (`app.py`) and English static UI (`static/index.html`, `styles.css`, `app.js`).
- `bellhaven_sync/cli.py`: Thin CLI entrypoint (`scrape`, `fetch-crm`, `snapshot`, `reconcile`, `queue`, `review`).

## Governance, Billing & Traceability Guardrails

- **Human-in-the-Loop Gate**: Nothing writes to Meridian CRM without an explicit click on **Approve & Save to CRM**. Rejections are recorded locally with zero CRM API calls.
- **Change of Ownership (CHOW) Billing SOP**:
  - If `lifetime_revenue > 0` **AND** `outstanding_ar > 0`: the existing account's `parent_id` is **preserved**; a new account is created under the target parent, and `chow_current_account` on the old account is linked to the new/successor account ID.
  - If `lifetime_revenue == 0` **OR** `outstanding_ar == 0`: the existing account is re-parented directly.
- **Live Pre-Flight Drift Check**: Right before applying a direct re-parent, `ApprovalService` re-reads the live CRM account (`GET /accounts/{id}`) and aborts (`409 Conflict`) if billing history (`revenue > 0` and `AR > 0`) appeared since the last sync.
- **Zero-Loss Traceability**: Active contacts on retiring duplicates are reassigned (`PATCH /contacts/{id}`) to the surviving account, prior CRM `note` values are preserved via appending, website Administrator & care offerings are recorded, and every applied decision stores a `before_snapshot` plus CSV audit export (`/api/audit-log/export.csv`).

## Daily Scheduling & Safe Re-Runs (Idempotency)

- **GitHub Actions**: [`.github/workflows/daily-sync.yml`](.github/workflows/daily-sync.yml) runs `python -m bellhaven_sync.cli reconcile` daily at `11:00 UTC` (with `workflow_dispatch`, `concurrency` protection, and SQLite state caching).
- **Cron**: [`schedule/crontab.example`](schedule/crontab.example) provides a daily `06:00` local cron job guarded by `flock`.
- **Safe Re-Runs**: Every proposal carries a deterministic `dedupe_key`. Re-running `reconcile` updates pending evidence in place without creating duplicates and **never** re-proposes items already marked `approved`, `rejected`, or `applied`.

## Setup

1. Copy `.env.example` to `.env` and set `BELLHAVEN_API_TOKEN`.
2. Create and activate the virtual environment, then install dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

## CLI Usage

```powershell
# Scrape all 35 Bellhaven website locations
python -m bellhaven_sync.cli scrape

# Fetch all CRM accounts and contacts (read-only GET)
python -m bellhaven_sync.cli fetch-crm

# Save local JSON snapshots to data/snapshots (gitignored)
python -m bellhaven_sync.cli snapshot

# Run matching & classification and queue proposals locally (no CRM writes)
python -m bellhaven_sync.cli reconcile
python -m bellhaven_sync.cli reconcile --from-snapshot data/snapshots

# Inspect the local proposal queue
python -m bellhaven_sync.cli queue --status pending

# Launch the local human-in-the-loop Review Desk UI
python -m bellhaven_sync.cli review
```
