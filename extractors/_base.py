"""Shared helpers for site extractors (session reuse, query cleaning, WP parsing)."""

from __future__ import annotations

import logging
import re
import threading
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import requests

from utils.anilist import is_valid_poster_url
from utils.anime_match import is_confident_match, matches_season, rank_series_candidates
from utils.proxy import create_scraper

log = logging.getLogger(__name__)

_TLS = threading.local()

_CHROME_ATTR_RE = re.compile(
    r"(?:^|[\s_-])(?:sidebar|secondary|widget-area|widget_|site-footer|site-header)(?:$|[\s_-])",
    re.I,
)

_QUERY_NOISE_RE = re.compile(
    r"(?i)\s*(?:—|-|\(|\[)?\s*(?:season\s*\d+|s\d+|hindi|dubbed|multi-audio|"
    r"dual\s*audio|tamil|telugu|uncensored|episodes).*$"
)


def get_shared_scraper(*, refresh: bool = False) -> requests.Session:
    """Return a thread-local CFBypassSession so clearance cookies persist across hops."""
    scraper = getattr(_TLS, "scraper", None)
    if refresh or scraper is None:
        scraper = create_scraper()
        _TLS.scraper = scraper
    return scraper


def clean_search_query(query: str) -> str:
    """Strip source badges, noise tags, diacritics, and season/language suffixes."""
    from utils.anime_match import _fold_ascii, strip_source_tags
    raw = _fold_ascii(strip_source_tags(str(query or "")))
    cleaned = _QUERY_NOISE_RE.sub("", raw).strip(" -–—:([")
    cleaned = re.sub(r"^[\s([{\"'`]+|[\s)\]}\"'`]+$", "", cleaned).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or raw.strip()


def extract_poster_url(container, base_url: str = "") -> str:
    """Extract the first valid poster image URL from a BeautifulSoup element."""
    if not container:
        return ""
    img = container.find("img")
    if not img:
        return ""
    for attr in ("data-src", "data-lazy-src", "data-original", "src"):
        raw = (img.get(attr) or "").strip()
        if not raw or raw.startswith("data:"):
            continue
        if raw.startswith("//"):
            raw = "https:" + raw
        elif raw.startswith("/") and base_url:
            raw = urljoin(base_url, raw)
        if is_valid_poster_url(raw):
            return raw
    return ""


def is_sidebar_or_chrome(el) -> bool:
    """Return True when a BS4 element sits inside a sidebar, nav, footer, or widget."""
    if not el:
        return False
    for parent in el.parents:
        name = getattr(parent, "name", None)
        if not name or name in ("body", "html", "[document]"):
            continue
        if name in ("aside", "footer", "nav"):
            return True
        pid = parent.get("id") or ""
        pcls = " ".join(parent.get("class") or ()) if isinstance(parent.get("class"), list) else (parent.get("class") or "")
        if _CHROME_ATTR_RE.search(f"{pid} {pcls}"):
            return True
    return False


def parse_wordpress_articles(
    html_text: str,
    *,
    source_name: str,
    base_url: str = "",
    exclude_href_parts: tuple[str, ...] = (),
    include_source: bool = True,
) -> list[dict]:
    """Parse standard WordPress ``<article>`` listings (title, url, poster)."""
    if not html_text:
        return []
    soup = BeautifulSoup(html_text, "html.parser")
    results: list[dict] = []
    seen: set[str] = set()

    for art in soup.find_all("article"):
        if is_sidebar_or_chrome(art):
            continue
        a = art.find("a", href=True)
        title_el = art.find(["h1", "h2", "h3", "h4"])
        if not a or not title_el:
            continue
        href = a["href"].strip()
        if not href:
            continue
        if not href.startswith("http") and base_url:
            href = urljoin(base_url, href)
        if href in seen:
            continue
        low_href = href.lower()
        if exclude_href_parts and any(p in low_href for p in exclude_href_parts):
            continue
        title = title_el.get_text(" ", strip=True)
        if not title:
            continue
        seen.add(href)
        item = {
            "title": title,
            "url": href,
            "poster": extract_poster_url(art, base_url),
        }
        if include_source:
            item["source"] = source_name
        results.append(item)
    return results


def pick_confident_post(
    results: list[dict],
    anime_title: str,
    season: int,
    *,
    allow_movies: bool = False,
) -> dict | None:
    """Return the highest-ranked result passing confidence, season, and movie checks."""
    ranked = rank_series_candidates(results, anime_title, season, allow_movies=allow_movies)
    return ranked[0] if ranked else None
