"""
AnimeDubHindi extractor — scrapes https://www.animedubhindi.link/
Provides high quality multi-audio Hindi anime episodes with direct download sources.
"""

from __future__ import annotations

import asyncio
import base64
import html
import logging
import re
from urllib.parse import quote_plus, urljoin, urlparse

from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

BASE_URL = "https://www.animedubhindi.one"


def _get_scraper():
    from extractors._base import get_shared_scraper
    return get_shared_scraper()


class AnimeDubHindiExtractor:
    """Extractor for AnimeDubHindi (https://www.animedubhindi.link/)."""

    def __init__(self):
        self.base_url = BASE_URL

    def _get_scraper(self):
        return _get_scraper()


    async def search(self, query: str) -> list[dict]:
        """Search AnimeDubHindi for anime matching *query*."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._sync_search, query)

    def _sync_search(self, query: str) -> list[dict]:
        s = _get_scraper()
        from extractors import domains
        from extractors._base import clean_search_query, is_sidebar_or_chrome
        domains.live_base(self, "animedubhindi", attr="base_url")
        # Clean source tags, diacritics, season suffixes, and special chars
        search_query = clean_search_query(query)
        clean_q = re.sub(r"[’'\"\-_:!?]+", " ", search_query).strip()
        clean_q = re.sub(r"\s+", " ", clean_q)
        search_url = f"{self.base_url}/?s={quote_plus(clean_q)}"
        try:
            r = s.get(search_url, timeout=12)
            if r.status_code != 200:
                log.warning("AnimeDubHindi search returned HTTP %d for '%s'", r.status_code, query)
                return []

            soup = BeautifulSoup(r.text, "html.parser")
            results = []
            seen_urls = set()

            # Read <article> headings first so sidebar filter headings
            # ("Language", "Genres") are never returned on empty searches.
            anchors = [
                a for a in soup.select("article h2 a[href], article h3 a[href]")
                if not is_sidebar_or_chrome(a)
            ]
            if not anchors:
                anchors = [
                    a for a in soup.select("h2 a[href], h3 a[href]")
                    if not is_sidebar_or_chrome(a)
                ]
            if not anchors:
                anchors = [a for a in soup.find_all("a", href=True) if not is_sidebar_or_chrome(a)]

            # Inspect post entries
            for a in anchors:
                href = a["href"].strip()
                if not href or href in seen_urls:
                    continue
                if not href.startswith("http") or href.rstrip("/") == self.base_url.rstrip("/"):
                    continue

                title = a.get_text(" ", strip=True) or (a.get("title") or "").strip()
                # Skip navigation / filter links
                if not title or len(title) < 4:
                    continue
                if any(bad in title.lower() for bad in ("home", "contact", "telegram", "author", "dmca", "privacy", "category", "tag", "schedule", "language", "genres", "filter")):
                    continue
                if any(bad in href.lower() for bad in ("/author/", "/category/", "/tag/", "/contact", "/page/", "schedule.php")):
                    continue

                # Look for poster thumbnail in parent element
                poster = ""
                parent = a.find_parent(["article", "div", "li"])
                if parent:
                    img = parent.find("img")
                    if img:
                        poster = img.get("src") or img.get("data-src") or ""

                seen_urls.add(href)
                results.append({
                    "title": title,
                    "url": href,
                    "poster": poster,
                    "source": "AnimeDubHindi",
                })

            log.info("AnimeDubHindi search for '%s' returned %d results", query, len(results))
            return results
        except Exception as e:
            log.warning("AnimeDubHindi search failed for '%s': %s", query, e)
            return []

    async def get_recent(self, page: int = 1) -> list[dict]:
        """Fetch recently released anime from AnimeDubHindi."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._sync_get_recent, page)

    def _sync_get_recent(self, page: int = 1) -> list[dict]:
        s = _get_scraper()
        from extractors import domains
        from extractors._base import parse_wordpress_articles
        domains.live_base(self, "animedubhindi", attr="base_url")
        url = f"{self.base_url}/page/{page}/" if page > 1 else self.base_url
        try:
            r = s.get(url, timeout=12)
            if r.status_code != 200:
                return []
            return parse_wordpress_articles(
                r.text, source_name="AnimeDubHindi", base_url=self.base_url,
            )
        except Exception as e:
            log.warning("AnimeDubHindi get_recent failed (page %d): %s", page, e)
            return []


    async def resolve_episode(
        self,
        anime_title: str,
        season: int = 1,
        episode: int = 1,
        quality_pref: str = "1080p",
    ) -> dict | None:
        """Resolve an episode stream or direct download link from AnimeDubHindi."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None, self._sync_resolve, anime_title, season, episode, quality_pref
        )

    def _sync_resolve(
        self,
        anime_title: str,
        season: int,
        episode: int,
        quality_pref: str,
    ) -> dict | None:
        s = _get_scraper()
        search_results = self._sync_search(anime_title)
        if not search_results:
            return None

        # V3 #5: confident title + strict season matching (no single-keyword guess).
        from utils.anime_match import rank_series_candidates
        ranked = rank_series_candidates(search_results, anime_title, season)
        target_post = ranked[0] if ranked else None

        if not target_post:
            log.info("AnimeDubHindi: No matching season %d post found for '%s'", season, anime_title)
            return None

        post_url = target_post["url"]
        log.info("AnimeDubHindi: Found target post: %s (%s)", target_post["title"], post_url)

        try:
            r = s.get(post_url, timeout=12)
            if r.status_code != 200:
                return None

            soup = BeautifulSoup(r.text, "html.parser")

            # Look for episode directory link (e.g. https://new.adhlinks.com/episode/{slug}/)
            ep_directory_url = None
            for a in soup.find_all("a", href=True):
                href = urljoin(post_url, a["href"].strip())
                if "/episode/" in href or "adhlinks" in href:
                    ep_directory_url = href
                    break

            page_soup = soup
            base_dir_url = post_url
            if ep_directory_url:
                log.info("AnimeDubHindi: Fetching episode directory: %s", ep_directory_url)
                r_dir = s.get(ep_directory_url, headers={"Referer": post_url}, timeout=12)
                if r_dir.status_code == 200:
                    page_soup = BeautifulSoup(r_dir.text, "html.parser")
                    base_dir_url = ep_directory_url

            # Search for the requested episode header
            # Examples: "Episode: 01", "Episode 1", "Episode: 1", "Episode 01"
            ep_patterns = [
                re.compile(rf"Episode\s*:\s*0*{episode}\b", re.I),
                re.compile(rf"Episode\s+0*{episode}\b", re.I),
                re.compile(rf"\bEp\s*:\s*0*{episode}\b", re.I),
                re.compile(rf"\bEp\s+0*{episode}\b", re.I),
            ]

            quality_map: dict[str, list[tuple[str, str]]] = {
                "480p": [],
                "720p": [],
                "1080p": [],
                "4K": [],
                "other": [],
            }

            # Strategy A: Modern pro-ep-card layout (e.g. on new.adhlinks.com)
            found_card = None
            for card in page_soup.find_all(class_="pro-ep-card"):
                title_el = card.find(class_="pro-ep-title") or card.find(["h4", "h3", "h2"])
                if title_el:
                    txt = title_el.get_text(strip=True)
                    if any(p.search(txt) for p in ep_patterns):
                        found_card = card
                        break

            if found_card:
                log.info("AnimeDubHindi: Matched pro-ep-card for episode %d", episode)
                for qw in found_card.find_all(class_="pro-quality-wrapper"):
                    q_el = qw.find(class_="pro-ep-quality")
                    q_txt = q_el.get_text(strip=True).lower() if q_el else ""
                    target_bucket = "other"
                    if "2160p" in q_txt or "4k" in q_txt:
                        target_bucket = "4K"
                    elif "480p" in q_txt:
                        target_bucket = "480p"
                    elif "720p" in q_txt:
                        target_bucket = "720p"
                    elif "1080p" in q_txt:
                        target_bucket = "1080p"
                    links = [(a.get_text(strip=True), urljoin(base_dir_url, a["href"])) for a in qw.find_all("a", href=True)]
                    quality_map[target_bucket].extend(links)
            else:
                # Strategy B: Sibling headers search
                found_header = None
                for h in page_soup.find_all(["h2", "h3", "h4", "p", "div"]):
                    txt = h.get_text(strip=True)
                    if any(p.search(txt) for p in ep_patterns) and len(txt) < 40:
                        found_header = h
                        break

                if not found_header:
                    log.info("AnimeDubHindi: Episode %d header/card not found on %s", episode, base_dir_url)
                    return None

                curr = found_header.find_next_sibling()
                while curr and curr.name not in ["h2", "h3"]:
                    elem_text = curr.get_text(" ", strip=True)
                    all_links = [(a.get_text(strip=True), urljoin(base_dir_url, a["href"])) for a in curr.find_all("a", href=True)]

                    if "480p" in elem_text.lower() and "720p" in elem_text.lower():
                        n = len(all_links)
                        if n >= 15:
                            quality_map["480p"].extend(all_links[:5])
                            quality_map["720p"].extend(all_links[5:10])
                            quality_map["1080p"].extend(all_links[10:15])
                        elif n >= 10:
                            quality_map["480p"].extend(all_links[:n // 2])
                            quality_map["720p"].extend(all_links[n // 2:])
                        else:
                            quality_map["other"].extend(all_links)
                    elif "2160p" in elem_text.lower() or "4k" in elem_text.lower():
                        quality_map["4K"].extend(all_links)
                    elif "480p" in elem_text.lower():
                        quality_map["480p"].extend(all_links)
                    elif "720p" in elem_text.lower():
                        quality_map["720p"].extend(all_links)
                    elif "1080p" in elem_text.lower():
                        quality_map["1080p"].extend(all_links)
                    else:
                        quality_map["other"].extend(all_links)

                    curr = curr.find_next_sibling()

            # V3 #2: exact requested bucket only — no fallback to other
            # qualities. V3 #4: "other" bucket stays "Unknown", never the
            # requested label. Extra fields keep the distinction explicit.
            from utils.anime_match import normalize_quality
            pref_norm = normalize_quality(quality_pref)
            if pref_norm == "Unknown":
                pref_norm = quality_pref.strip().lower()
            q_order = [pref_norm]

            # Try resolving direct link from the chosen quality bucket
            for q_cand in q_order:
                candidates = quality_map.get(q_cand, [])
                if not candidates:
                    continue

                # Link preference: HubCloud (direct cloud fast stream) -> Multi -> MEGA -> Fpress -> others
                def _link_priority(item: tuple[str, str]) -> int:
                    label, u = item[0].lower(), item[1].lower()
                    if "hubcloud" in label or "hubcloud" in u:
                        return 0
                    if "multi" in label or "re.php" in u:
                        return 1
                    if "fpress" in label or "filepress" in u or "fpgo" in u:
                        return 2
                    if "mega" in label or "redirect.php" in u:
                        return 3
                    return 4

                candidates.sort(key=_link_priority)

                resolved_entries: list[dict] = []
                q_label = q_cand if q_cand != "other" else "Unknown"

                for label, target_url in candidates:
                    log.info("AnimeDubHindi: Trying %s link (%s) [%s]: %s", label, q_cand, target_url[:80], target_url)
                    resolved_u: str | None = None

                    # 0. HubCloud / Gamerxyt link (resolves to Google Cloud direct stream)
                    if "hubcloud" in target_url.lower() or "gamerxyt" in target_url.lower():
                        try:
                            from extractors.animedrive import animedrive
                            resolved_u = animedrive._resolve_hubcloud(s, target_url)
                        except Exception as he:
                            log.warning("AnimeDubHindi HubCloud resolution failed: %s", he)

                    # 1. Multi link via /re.php?data=...
                    elif "re.php" in target_url:
                        try:
                            r_re = s.get(target_url, headers={"Referer": base_dir_url}, timeout=10)
                            m_redir = re.search(r'redirectUrl\s*=\s*["\']([^"\']+)["\']', r_re.text)
                            if m_redir:
                                raw_b64 = m_redir.group(1).strip()
                                raw_b64 += "=" * (-len(raw_b64) % 4)
                                target_dest = base64.b64decode(raw_b64).decode("utf-8", errors="ignore").strip()
                                log.info("AnimeDubHindi: Decoded re.php destination: %s", target_dest)

                                if "hubcloud" in target_dest.lower() or "gamerxyt" in target_dest.lower():
                                    from extractors.animedrive import animedrive
                                    resolved_u = animedrive._resolve_hubcloud(s, target_dest)
                                elif "filesforever" in target_dest:
                                    r_ff = s.get(target_dest, timeout=10)
                                    m_src = re.search(r'name=["\']source_url["\']\s+value=["\']([^"\']+)["\']', r_ff.text)
                                    if m_src:
                                        resolved_u = html.unescape(m_src.group(1).strip())
                                else:
                                    resolved_u = target_dest
                        except Exception as e:
                            log.warning("AnimeDubHindi re.php resolution failed: %s", e)

                    # 2. MEGA link via /redirect.php?data=...
                    elif "redirect.php" in target_url:
                        try:
                            r_red = s.get(target_url, headers={"Referer": base_dir_url}, allow_redirects=False, timeout=10)
                            loc = r_red.headers.get("Location")
                            if loc:
                                resolved_u = urljoin(target_url, loc)
                        except Exception as e:
                            log.warning("AnimeDubHindi redirect.php resolution failed: %s", e)

                    # 3. Fpress / Filepress / Pixeldrain / direct stream
                    elif any(k in target_url.lower() for k in ("fpgo.xyz", "filepress", "pixeldrain", ".mkv", ".mp4", ".m3u8")):
                        if "pixeldrain" in target_url.lower() and "/u/" in target_url:
                            resolved_u = target_url.replace("/u/", "/api/file/")
                        else:
                            resolved_u = target_url

                    if resolved_u:
                        resolved_entries.append({
                            "url": resolved_u,
                            "quality": q_label,
                            "requested_quality": quality_pref,
                            "detected_quality": q_label,
                            "verified_quality": q_label,
                            "source": "AnimeDubHindi",
                            "poster": target_post.get("poster"),
                        })
                        if len(resolved_entries) >= 3:
                            break

                if resolved_entries:
                    best = dict(resolved_entries[0])
                    alts = [e["url"] for e in resolved_entries[1:] if e["url"] != best["url"]]
                    if alts:
                        best["alternates"] = alts
                    return best

            return None
        except Exception as e:
            log.warning("AnimeDubHindi resolution error for '%s' S%dE%d: %s", anime_title, season, episode, e)
            return None


animedubhindi = AnimeDubHindiExtractor()
