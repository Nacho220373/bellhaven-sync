"""Command-line entrypoint for scraping, CRM snapshots, reconciliation, and the Review App."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from bellhaven_sync.config import load_settings
from bellhaven_sync.crm import MeridianCRMReadClient, MeridianCRMWriteClient
from bellhaven_sync.matching import ReconciliationEngine
from bellhaven_sync.models import CRMAccount, CRMContact, WebsiteLocation
from bellhaven_sync.review_app import create_app
from bellhaven_sync.scraper import BellhavenScraper
from bellhaven_sync.services import ApprovalService
from bellhaven_sync.storage import ReconciliationStore


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def _load_snapshot_inputs(
    snapshot_dir: Path,
) -> tuple[list[WebsiteLocation], list[CRMAccount], list[CRMContact]]:
    raw_locs = json.loads((snapshot_dir / "website_locations.json").read_text(encoding="utf-8"))
    raw_accs = json.loads((snapshot_dir / "crm_accounts.json").read_text(encoding="utf-8"))
    raw_cons = json.loads((snapshot_dir / "crm_contacts.json").read_text(encoding="utf-8"))

    locations = [
        WebsiteLocation(
            name=item["name"],
            slug=item["slug"],
            address=item["address"],
            city=item["city"],
            state=item["state"],
            zip=item["zip"],
            care_offerings=tuple(item.get("care_offerings", ())),
            administrator=item.get("administrator", ""),
            phone=item.get("phone", ""),
            url=item.get("url", ""),
            discovered_from=tuple(item.get("discovered_from", ())),
        )
        for item in raw_locs
    ]
    accounts = [CRMAccount.from_api(item) for item in raw_accs]
    contacts = [CRMContact.from_api(item) for item in raw_cons]
    return locations, accounts, contacts


def _print_scrape_summary(locations: list[WebsiteLocation]) -> None:
    states = dict(sorted(Counter(loc.state for loc in locations).items()))
    offerings = dict(
        sorted(Counter(o for loc in locations for o in loc.care_offerings).items())
    )
    print(f"Scraped {len(locations)} Bellhaven locations.")
    print(f"States: {states}")
    print(f"Care offerings: {offerings}")


def _print_crm_summary(
    me: dict[str, Any],
    accounts: list[CRMAccount],
    contacts: list[CRMContact],
) -> None:
    parent_accounts = [a for a in accounts if not a.parent_id or "(Parent Account)" in a.name]
    bellhaven_children = [
        a for a in accounts if "Bellhaven Senior Living" in a.parent_name
    ]
    print(f"CRM token verified for: {me.get('candidate', 'unknown')}")
    print(
        f"CRM accounts fetched: {len(accounts)} "
        f"(parent/unparented={len(parent_accounts)}, Bellhaven children={len(bellhaven_children)})"
    )
    print(f"CRM contacts fetched: {len(contacts)}")


def _run_live_reconcile(settings: Any, store: ReconciliationStore) -> dict[str, Any]:
    with BellhavenScraper(settings.website_url, timeout=settings.request_timeout) as scraper:
        locations = scraper.scrape_all()
    with MeridianCRMReadClient(
        settings.api_base_url,
        settings.api_token,
        timeout=settings.request_timeout,
    ) as crm:
        accounts = crm.list_accounts()
        contacts = crm.list_contacts()

    result = ReconciliationEngine().reconcile(locations, accounts, contacts)
    return store.record_reconciliation(result)


def cmd_scrape(args: argparse.Namespace) -> int:
    settings = load_settings(require_token=False)
    with BellhavenScraper(settings.website_url, timeout=settings.request_timeout) as scraper:
        locations = scraper.scrape_all()
    _print_scrape_summary(locations)
    if args.out:
        out_path = Path(args.out)
        _write_json(out_path, [loc.to_dict() for loc in locations])
        print(f"Saved scraped locations to {out_path}")
    return 0


def cmd_fetch_crm(args: argparse.Namespace) -> int:
    settings = load_settings(require_token=True)
    with MeridianCRMReadClient(
        settings.api_base_url,
        settings.api_token,
        timeout=settings.request_timeout,
    ) as crm:
        me = crm.get_me()
        accounts = crm.list_accounts()
        contacts = crm.list_contacts()
    _print_crm_summary(me, accounts, contacts)
    if args.out_dir:
        out_dir = Path(args.out_dir)
        _write_json(out_dir / "crm_accounts.json", [a.to_dict() for a in accounts])
        _write_json(out_dir / "crm_contacts.json", [c.to_dict() for c in contacts])
        print(f"Saved CRM data to {out_dir}")
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    settings = load_settings(require_token=True)
    out_dir = Path(args.out_dir) if args.out_dir else settings.data_dir / "snapshots"

    with BellhavenScraper(settings.website_url, timeout=settings.request_timeout) as scraper:
        locations = scraper.scrape_all()
    with MeridianCRMReadClient(
        settings.api_base_url,
        settings.api_token,
        timeout=settings.request_timeout,
    ) as crm:
        me = crm.get_me()
        accounts = crm.list_accounts()
        contacts = crm.list_contacts()

    _print_scrape_summary(locations)
    _print_crm_summary(me, accounts, contacts)

    _write_json(out_dir / "website_locations.json", [loc.to_dict() for loc in locations])
    _write_json(out_dir / "crm_accounts.json", [a.to_dict() for a in accounts])
    _write_json(out_dir / "crm_contacts.json", [c.to_dict() for c in contacts])
    print(f"Snapshot written to {out_dir}")
    return 0


def cmd_reconcile(args: argparse.Namespace) -> int:
    if args.from_snapshot:
        settings = load_settings(require_token=False)
        locations, accounts, contacts = _load_snapshot_inputs(Path(args.from_snapshot))
        db_path = Path(args.db) if args.db else settings.data_dir / "bellhaven_sync.db"
        result = ReconciliationEngine().reconcile(locations, accounts, contacts)
        store = ReconciliationStore(db_path)
        stats = store.record_reconciliation(result)
        by_type = dict(sorted(Counter(p.proposal_type for p in result.proposals).items()))
    else:
        settings = load_settings(require_token=True)
        db_path = Path(args.db) if args.db else settings.data_dir / "bellhaven_sync.db"
        store = ReconciliationStore(db_path)
        stats = _run_live_reconcile(settings, store)
        by_type = dict(sorted(Counter(p["proposal_type"] for p in store.list_proposals("all")).items()))

    print(
        f"Reconciliation run #{stats['run_id']} complete (db={db_path}): "
        f"website={stats['website_count']}, crm_accounts={stats['crm_accounts_count']}, "
        f"clean_matches={stats['clean_matches']}"
    )
    print(
        f"Proposals: created={stats['proposals_created']}, "
        f"already_pending={stats['proposals_already_pending']}, "
        f"skipped_decided={stats['proposals_skipped_decided']}"
    )
    print(f"Proposal breakdown: {by_type}")
    return 0


def cmd_queue(args: argparse.Namespace) -> int:
    settings = load_settings(require_token=False)
    db_path = Path(args.db) if args.db else settings.data_dir / "bellhaven_sync.db"
    store = ReconciliationStore(db_path)
    proposals = store.list_proposals(status=args.status)
    print(f"Proposals (status={args.status}, count={len(proposals)}, db={db_path}):")
    for p in proposals:
        target = p["target_account_id"] or "NEW"
        print(
            f"  [{p['id']:2d}] {p['status']:8s} | {p['proposal_type']:16s} | "
            f"{p['confidence']:6s} | {target:18s} | {p['title']}"
        )
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    settings = load_settings(require_token=True)
    db_path = Path(args.db) if args.db else settings.data_dir / "bellhaven_sync.db"
    store = ReconciliationStore(db_path)

    def writer_factory() -> MeridianCRMWriteClient:
        return MeridianCRMWriteClient(
            settings.api_base_url,
            settings.api_token,
            timeout=settings.request_timeout,
        )

    approval_service = ApprovalService(
        store=store,
        writer_factory=writer_factory,
        sync_runner=lambda: _run_live_reconcile(settings, store),
    )
    crm_browser_base_url = f"{settings.website_url}/crm/{settings.api_token}/accounts"
    app = create_app(
        store=store,
        approval_service=approval_service,
        crm_browser_base_url=crm_browser_base_url,
    )
    print(f"Starting Bellhaven Review App at http://{args.host}:{args.port} (db={db_path})")
    app.run(host=args.host, port=args.port, debug=False)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bellhaven_sync",
        description="Bellhaven Senior Living website scraper, reconciliation engine, and Review App CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_scrape = subparsers.add_parser("scrape", help="Scrape all Bellhaven website locations.")
    p_scrape.add_argument("--out", help="Optional JSON output file path.")
    p_scrape.set_defaults(func=cmd_scrape)

    p_crm = subparsers.add_parser("fetch-crm", help="Fetch CRM accounts and contacts (read-only).")
    p_crm.add_argument("--out-dir", help="Optional directory to save CRM JSON files.")
    p_crm.set_defaults(func=cmd_fetch_crm)

    p_snap = subparsers.add_parser(
        "snapshot",
        help="Scrape website and fetch CRM data into local JSON snapshots.",
    )
    p_snap.add_argument(
        "--out-dir",
        default="data/snapshots",
        help="Target directory for snapshot JSON files (default: data/snapshots).",
    )
    p_snap.set_defaults(func=cmd_snapshot)

    p_rec = subparsers.add_parser(
        "reconcile",
        help="Run matching & classification and store idempotent proposals in SQLite (no CRM writes).",
    )
    p_rec.add_argument(
        "--from-snapshot",
        help="Optional snapshot directory instead of live scraping/API calls.",
    )
    p_rec.add_argument(
        "--db",
        help="SQLite database path (default: data/bellhaven_sync.db).",
    )
    p_rec.set_defaults(func=cmd_reconcile)

    p_queue = subparsers.add_parser(
        "queue",
        help="List proposals stored in the local reconciliation queue.",
    )
    p_queue.add_argument(
        "--status",
        default="pending",
        choices=["pending", "approved", "rejected", "applied", "all"],
        help="Filter proposals by status (default: pending).",
    )
    p_queue.add_argument(
        "--db",
        help="SQLite database path (default: data/bellhaven_sync.db).",
    )
    p_queue.set_defaults(func=cmd_queue)

    p_review = subparsers.add_parser(
        "review",
        help="Launch the local human-in-the-loop Review App web UI.",
    )
    p_review.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    p_review.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000).")
    p_review.add_argument("--db", help="SQLite database path (default: data/bellhaven_sync.db).")
    p_review.set_defaults(func=cmd_review)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
