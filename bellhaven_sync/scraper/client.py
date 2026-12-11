"""HTTP client for scraping all Bellhaven Senior Living community pages."""

from __future__ import annotations

from collections import defaultdict
from urllib.parse import urlparse

import httpx

from bellhaven_sync.models import WebsiteLocation
from bellhaven_sync.scraper.parser import (
    extract_community_links,
    extract_pagination_links,
    parse_community_detail,
)


class BellhavenScraper:
    """Crawls the Bellhaven website and extracts structured community locations."""

    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(timeout=timeout, follow_redirects=True)

    def __enter__(self) -> BellhavenScraper:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def _source_label(self, url: str) -> str:
        parsed = urlparse(url)
        path = parsed.path or "/"
        return f"{path}?{parsed.query}" if parsed.query else path

    def _record_links(
        self,
        html: str,
        source_url: str,
        discovered: dict[str, list[str]],
    ) -> None:
        source_label = self._source_label(source_url)
        for link in extract_community_links(html, self.base_url):
            if source_label not in discovered[link]:
                discovered[link].append(source_label)

    def scrape_all(self) -> list[WebsiteLocation]:
        """Scrape all Bellhaven communities across static highlights and directory pages."""
        discovered: dict[str, list[str]] = defaultdict(list)

        # Crawl homepage and /about first to capture featured communities not in /communities.
        for path in ("/", "/about"):
            url = f"{self.base_url}{path}"
            resp = self._client.get(url)
            resp.raise_for_status()
            self._record_links(resp.text, url, discovered)

        # Crawl paginated /communities directory.
        visited_pages: set[str] = set()
        queue: list[str] = [f"{self.base_url}/communities"]
        while queue:
            page_url = queue.pop(0)
            if page_url in visited_pages:
                continue
            visited_pages.add(page_url)

            resp = self._client.get(page_url)
            resp.raise_for_status()
            self._record_links(resp.text, page_url, discovered)

            for next_url in extract_pagination_links(resp.text, page_url):
                if next_url not in visited_pages and next_url not in queue:
                    queue.append(next_url)

        locations: list[WebsiteLocation] = []
        for detail_url in sorted(discovered):
            resp = self._client.get(detail_url)
            resp.raise_for_status()
            loc = parse_community_detail(
                resp.text,
                detail_url,
                discovered_from=tuple(discovered[detail_url]),
            )
            locations.append(loc)

        return sorted(locations, key=lambda loc: loc.slug)
