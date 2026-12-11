"""Pure HTML parsing functions for Bellhaven Senior Living website pages."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from bellhaven_sync.models import WebsiteLocation

CITY_STATE_ZIP_RE = re.compile(r"^(.*?),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$")


def _normalize_url(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path.rstrip("/") or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{parsed.scheme}://{parsed.netloc}{path}{query}"


def extract_community_links(html: str, base_url: str) -> list[str]:
    """Extract normalized `/communities/<slug>` detail URLs from an HTML page."""
    soup = BeautifulSoup(html, "html.parser")
    base_netloc = urlparse(base_url).netloc
    seen: set[str] = set()
    urls: list[str] = []

    for anchor in soup.find_all("a", href=True):
        full_url = urljoin(base_url.rstrip("/") + "/", anchor["href"])
        parsed = urlparse(full_url)
        if parsed.netloc != base_netloc:
            continue
        clean_path = parsed.path.rstrip("/")
        if not clean_path.startswith("/communities/") or clean_path == "/communities":
            continue
        normalized = f"{parsed.scheme}://{parsed.netloc}{clean_path}"
        if normalized not in seen:
            seen.add(normalized)
            urls.append(normalized)

    return urls


def extract_pagination_links(html: str, current_url: str) -> list[str]:
    """Extract normalized directory pagination URLs from `div.pager`."""
    soup = BeautifulSoup(html, "html.parser")
    pager = soup.find("div", class_="pager")
    if not pager:
        return []

    seen: set[str] = set()
    urls: list[str] = []
    for anchor in pager.find_all("a", href=True):
        full_url = urljoin(current_url, anchor["href"])
        parsed = urlparse(full_url)
        clean_path = parsed.path.rstrip("/")
        qs = parse_qs(parsed.query)
        # Canonicalize page=1 to /communities to avoid scraping the first page twice.
        if clean_path == "/communities" and qs.get("page") == ["1"]:
            normalized = f"{parsed.scheme}://{parsed.netloc}/communities"
        else:
            normalized = _normalize_url(full_url)
        if normalized not in seen:
            seen.add(normalized)
            urls.append(normalized)

    return urls


def parse_city_state_zip(line: str) -> tuple[str, str, str]:
    """Parse a `'City, ST 12345'` line into `(city, state, zip_code)`."""
    match = CITY_STATE_ZIP_RE.match(line.strip())
    if not match:
        raise ValueError(f"Could not parse city/state/zip from line: {line!r}")
    return match.group(1).strip(), match.group(2).strip(), match.group(3).strip()


def parse_community_detail(
    html: str,
    detail_url: str,
    discovered_from: tuple[str, ...] = (),
) -> WebsiteLocation:
    """Parse a community detail HTML page into a validated `WebsiteLocation`."""
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h1")
    name = heading.get_text(" ", strip=True) if heading else ""

    dl = soup.find("dl", class_="detail")
    if dl is None:
        raise ValueError(f"Missing `<dl class='detail'>` on community page: {detail_url}")

    address = ""
    city = ""
    state = ""
    zip_code = ""
    care_offerings: list[str] = []
    administrator = ""
    phone = ""

    for dt in dl.find_all("dt"):
        dd = dt.find_next_sibling("dd")
        if dd is None:
            continue
        label = dt.get_text(" ", strip=True).lower()
        if "address" in label:
            lines = [ln.strip() for ln in dd.get_text("\n", strip=True).split("\n") if ln.strip()]
            if len(lines) < 2:
                raise ValueError(f"Incomplete address block on {detail_url}: {lines!r}")
            address = lines[0]
            city, state, zip_code = parse_city_state_zip(lines[1])
        elif "care" in label:
            badges = [b.get_text(" ", strip=True) for b in dd.find_all(class_="badge")]
            care_offerings = [b for b in badges if b] or [dd.get_text(" ", strip=True)]
        elif "administrator" in label:
            administrator = dd.get_text(" ", strip=True)
        elif "phone" in label:
            phone = dd.get_text(" ", strip=True)

    slug = urlparse(detail_url).path.rstrip("/").split("/")[-1]
    location = WebsiteLocation(
        name=name,
        slug=slug,
        address=address,
        city=city,
        state=state,
        zip=zip_code,
        care_offerings=tuple(care_offerings),
        administrator=administrator,
        phone=phone,
        url=detail_url,
        discovered_from=discovered_from,
    )

    missing = [
        field_name
        for field_name, val in [
            ("name", location.name),
            ("address", location.address),
            ("city", location.city),
            ("state", location.state),
            ("zip", location.zip),
            ("care_offerings", location.care_offerings),
        ]
        if not val
    ]
    if missing:
        raise ValueError(f"Missing required fields {missing} on {detail_url}")

    return location
