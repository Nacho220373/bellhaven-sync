"""Command-line entrypoint for Step 1 read-only scraping and CRM snapshots."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from bellhaven_sync.config import load_settings
from bellhaven_sync.crm import MeridianCRMReadClient
from bellhaven_sync.models import CRMAccount, CRMContact, WebsiteLocation
from bellhaven_sync.scraper import BellhavenScraper


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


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
    print(f"CRM accounts fetched: {len(accounts)} (parent/unparented={len(parent_accounts)}, Bellhaven children={len(bellhaven_children)})")
    print(f"CRM contacts fetched: {len(contacts)}")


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bellhaven_sync",
        description="Bellhaven Senior Living website scraper and Meridian CRM read-only CLI.",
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

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
