# Bellhaven Sync

Reconciliation pipeline and human-in-the-loop review tool for syncing Bellhaven Senior Living community listings with Meridian CRM sandbox accounts.

## Architecture (Separation of Concerns)

- `bellhaven_sync/config.py`: Environment configuration (`load_settings`).
- `bellhaven_sync/models.py`: Pure domain models (`WebsiteLocation`, `CRMAccount`, `CRMContact`, `CleanMatch`, `ProposalDraft`, `ReconciliationResult`).
- `bellhaven_sync/scraper/`:
  - `parser.py`: Pure HTML parsing functions (no network I/O).
  - `client.py`: `BellhavenScraper` crawling `/` (featured links), `/about`, paginated `/communities`, and `/communities/<slug>` detail pages.
- `bellhaven_sync/crm/`:
  - `client.py`: `MeridianCRMReadClient` (strictly read-only `GET` operations).
  - `writer.py`: `MeridianCRMWriteClient` (`POST /accounts`, `PATCH /accounts/{account_id}` used only on explicit approval).
- `bellhaven_sync/matching/`:
  - `normalizer.py`: Pure address/text/phone normalization, care-type mapping, and CHOW rule check.
  - `scorer.py`: Physical-address & P.O. Box matching, decoy detection, and deterministic duplicate survivor selection.
  - `engine.py`: `ReconciliationEngine` classifying clean matches, creations, updates, duplicates, CHOW splits/divestitures, and orphans.
- `bellhaven_sync/storage/store.py`: `ReconciliationStore` persisting runs, match audits, and idempotent review proposals in SQLite (`data/bellhaven_sync.db`).
- `bellhaven_sync/services/approval_service.py`: `ApprovalService` enforcing pending-state checks, CHOW billing guardrails, and controlled write-back on approval.
- `bellhaven_sync/review_app/`: Thin Flask API (`app.py`) and English static UI (`static/index.html`, `styles.css`, `app.js`).
- `bellhaven_sync/cli.py`: Thin CLI entrypoint (`scrape`, `fetch-crm`, `snapshot`, `reconcile`, `queue`, `review`).

## Change of Ownership (CHOW) Billing SOP

Whenever an account needs to move to a different `parent_id`:
- If `lifetime_revenue > 0` **AND** `outstanding_ar > 0`: the existing account's `parent_id` is **preserved**; a new account is created under the target parent, and `chow_current_account` on the old account is linked to the new/successor account ID.
- If `lifetime_revenue == 0` **OR** `outstanding_ar == 0`: the existing account is re-parented directly.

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

# Launch the local human-in-the-loop Review App UI
python -m bellhaven_sync.cli review
```
