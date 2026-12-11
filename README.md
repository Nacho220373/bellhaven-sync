# Bellhaven Sync

Reconciliation pipeline and human-in-the-loop review tool for syncing Bellhaven Senior Living community listings with Meridian CRM sandbox accounts.

## Architecture (Separation of Concerns)

- `bellhaven_sync/config.py`: Environment configuration (`load_settings`).
- `bellhaven_sync/models.py`: Pure domain models (`WebsiteLocation`, `CRMAccount`, `CRMContact`).
- `bellhaven_sync/scraper/`:
  - `parser.py`: Pure HTML parsing functions (no network I/O).
  - `client.py`: `BellhavenScraper` crawling `/` (featured links), `/about`, paginated `/communities`, and `/communities/<slug>` detail pages.
- `bellhaven_sync/crm/client.py`: `MeridianCRMReadClient` (strictly read-only `GET` operations in Step 1).
- `bellhaven_sync/cli.py`: Thin CLI entrypoint (`scrape`, `fetch-crm`, `snapshot`).

## Setup

1. Copy `.env.example` to `.env` and set `BELLHAVEN_API_TOKEN`.
2. Create and activate the virtual environment, then install dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

## Step 1 CLI Usage (Read-Only)

```powershell
# Scrape all 35 Bellhaven website locations
python -m bellhaven_sync.cli scrape

# Fetch all CRM accounts and contacts (read-only GET)
python -m bellhaven_sync.cli fetch-crm

# Save local JSON snapshots to data/snapshots (gitignored)
python -m bellhaven_sync.cli snapshot
```
