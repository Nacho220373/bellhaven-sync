# Bellhaven CRM Reconciliation — Engineering Writeup

## 1. Matching & Classification Approach

- **Complete Website Discovery (35/35 Communities)**: The `/communities` directory paginates across 3 pages listing 34 communities, while the 35th community (`Bellhaven Meadows of Findlay`) appears only in a homepage (`/`) notice. The scraper crawls `/`, `/about`, all paginated `/communities` pages, and every `/communities/<slug>` detail page to capture all 35 active communities with `name`, `address`, `city`, `state`, `zip`, `care_offerings`, `administrator`, and `phone`.
- **Deterministic Address-First Matching**:
  - Primary matching requires exact normalized physical street + city + state (normalizing directionals such as `NW`/`Northwest` and street types such as `Pike`/`Pk`, `Street`/`St`).
  - Secondary fallback handles P.O. Box billing streets in the same city and state only when corroborated by exact facility name, phone number, or Administrator contact (`Bellhaven of Ashtabula`).
  - Lookalike facilities that share only a name across states (`Amberly Manor` in Hudson, OH vs. Colorado Springs, CO) or share a city/ZIP with a different physical street (`Bellhaven at Union Square` at `118 Union Square Dr` vs. `Union Square Senior Living` at `240 Market St`) are explicitly rejected and surfaced as **ruled-out decoys** in the reviewer's evidence panel.
- **Governance, Billing SOP & Idempotency**:
  - **Human-in-the-Loop Gate**: Daily/CLI reconciliation is strictly read-only against Meridian CRM (`MeridianCRMReadClient`); mutations (`MeridianCRMWriteClient`) run only upon explicit approval in the Review Desk.
  - **Idempotency**: Proposals are persisted in SQLite (`data/bellhaven_sync.db`) keyed by a deterministic `dedupe_key`. Re-running `reconcile` updates pending evidence in place without duplicating rows and never re-proposes items already marked `approved`, `rejected`, or `applied`.
  - **Zero-Loss Traceability & Pre-Flight Check**: Before mutating an account, `ApprovalService` re-reads the live CRM record to prevent CHOW drift (`409 Conflict` if `revenue > 0` and `AR > 0` appeared since sync), preserves prior CRM notes by appending (`|`), captures a `before_snapshot`, and exports full audit history to CSV.

---

## 2. Key Non-Trivial Decisions

- **Change of Ownership (CHOW) Billing SOP (`lifetime_revenue > 0` AND `outstanding_ar > 0`)**:
  - **Inbound CHOW (2 cases)**: `Bellhaven of Marietta` (`001A34WFSUYHCRBLFT`, revenue `$51,250`, AR `$3,800` → created new Bellhaven account `001BB4813982DA125D` and linked `chow_current_account`) and `Bellhaven of Tiffin` (`001U6RW32TY0WSXZZB`, revenue `$84,000`, AR `$12,400` → created new Bellhaven account `001127062CC266112A` and linked `chow_current_account`), preserving both legacy `Cedar Trail` accounts intact.
  - **Outbound Divestiture CHOW (1 case)**: `Bellhaven of Sandusky` (`001SXSF4ELF0Z2LGDM`, revenue `$130,000`, AR `$5,200`) is absent from Bellhaven's website while `Millstone Care of Sandusky` (`0017JP8Z1UQ763BVK3`) operates at `2715 Columbus Ave`. Per CHOW SOP, we preserve the old Bellhaven account and link `chow_current_account` to `0017JP8Z1UQ763BVK3` (leaving `Frank Dietz` on the preserved billing record).
  - **Direct Re-Parents (`AR = $0`, 4 cases)**: `Bellhaven Crossings of Lima`, `Bellhaven Meadows of Findlay`, `Bellhaven of Zanesville`, and the Kettering survivor all have `outstanding_ar == 0`, making direct `parent_id` updates safe.
- **Duplicate Clusters (5 clusters, 7 losing accounts retired)**:
  - Deterministic survivor ranking prioritizes billing history, existing Bellhaven parent, website Administrator/phone match, active contacts, parent presence, and exact street match.
  - Retired copies across Monroe (2), Kettering (2 — across Harborview, Cedar Trail, and unparented), Port Clinton (1), Erie (1), and Owosso (1) are marked `status = Inactive` with `duplicate_of_account` pointing to the surviving ID.
  - On **Bellhaven of Owosso**, the losing copy (`001QU150PM4Z15UA71`) holds an active contact (`Tricia Lindqvist`, Admissions Director); the approval workflow automatically reassigns her via `PATCH /api/v1/contacts/{contact_id}` to the surviving record (`001EGU7BMJ942ZTRE6`) before retiring the duplicate.
- **Orphans & Human Rejection**:
  - `Bellhaven Care Center of Alliance` (`00116ETS45BL7DTQP7`) and `Bellhaven of Coldwater` (`0016PVXH4B25HWR7QE`) no longer appear on Bellhaven's website and have no competing operator at their addresses; they are flagged `Needs Review` with audit notes.
  - `Bellhaven of Ashtabula` (`001NXP9X46CWEPSLSV`, `PO Box 517` vs. `3156 W Prospect Rd`) was intentionally **rejected** in the Review Desk to preserve billing P.O. Box mail delivery.
- **Final Verified CRM End State**:
  - `28` proposals approved & applied (`0` pending), `1` intentionally rejected (`Ashtabula` P.O. Box), `127` total CRM accounts (`121` initial + `4` new communities + `2` CHOW Bellhaven accounts), `1` active contact reassigned (`Tricia Lindqvist`), and live post-cleanup re-run yielding `34` clean matches, `0` new proposals, and `1` skipped rejected decision.

---

## 3. How I Used AI Tools

- I used an AI coding agent in an exploratory, step-by-step workflow: starting with a read-only discovery pass (inspecting the HTML, OpenAPI spec, and exporting Excel snapshots to uncover edge cases like the 35th homepage location, `Amberly Manor` CO/OH collision, and `Sandusky → Millstone`), then enforcing Separation of Concerns, prompt-injection guardrails on external inputs, and multiple UX passes to make the Review Desk clear for a non-technical reviewer.
- I deliberately kept the runtime reconciliation and CHOW pipeline **100% deterministic** (zero LLM calls in production execution) to guarantee repeatability, zero API cost/rate limits, data privacy, and strict enforcement of billing rules.

---

## 4. What I'd Build Next

1. **Multi-User Persistence**: Swap `ReconciliationStore` from local SQLite to PostgreSQL with reviewer identity/role tracking while keeping the pure matching and service layers unchanged.
2. **Multi-Operator Scraping & Drift Alerts**: Abstract operator-specific HTML adapters and send daily Slack/email digests summarizing new proposals and any website/API schema changes.
3. **Contact Sync & Automated CI Suite**: Add contact reconciliation for website Administrators missing from CRM and run automated regression tests in GitHub Actions against synthetic CRM fixtures.
