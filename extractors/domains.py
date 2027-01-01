"""Live domain resolver — survives source domain rotations.

These sites rotate domains without notice (``animedekho.app`` → ``animedekho.tv``;
``toonanime.tv`` → ``ww547.toonanime.tv``). Hardcoding one host means the bot
dies on every move and someone has to ship a code change.

This module resolves the *live* origin for a source at runtime:

1. an explicit operator override wins (``<KEY>_BASE_URL`` env var)
2. otherwise probe the known candidates, **follow redirects**, and adopt the
   final origin
3. park/junk hosts (expired-domains, ``ww<digits>.``, sedo, bodis …) are
   rejected, so a squatted mirror is never selected
4. the verdict is cached (successes long, failures short) so we don't probe on
   every call

Only the origin (``scheme://host``) is resolved; paths stay with the callers.
"""

from __future__ import annotations

import logging
import os
import re
import time
from urllib.parse import urlparse
from utils.proxy import aiohttp_proxy_kwargs, requests_proxies

log = logging.getLogger(__name__)

#: Known candidate origins per source key, best-first.
KNOWN_ALTERNATES: dict[str, list[str]] = {
    "animedekho": ["https://animedekho.tv"],
    "toonflix": ["https://toonflix.me", "https://toonflix.in"],
    "animedrive": [
        "https://animedrive.in",
        "https://animedrive.cc",
        "https://animedrive.me",
    ],
    "toonanime": [
        "https://toonanime.cc",
        "https://toonanime.biz",
        "https://toonanime.tv",
        "https://toonanimes.com",
    ],
    "toono": ["https://toono.app"],
    "rareanimes": [
        "https://www.rareanimes.click",
        "https://rareanimes.click",
        "https://www.rareanimes.foo",
        "https://rareanimes.foo",
        "https://www.rareanimes.mov",
        "https://rareanimes.mov",
    ],
    "deadtoons": ["https://deadtoons.sbs"],
    "toonworld4all": ["https://toonworld4all.me"],
    "animedubhindi": [
        "https://www.animedubhindi.one",
        "https://animedubhindi.one",
        "https://www.animedubhindi.link",
    ],
    "4khdhub": [
        "https://4khdhub.lol",
        "https://4khdhub.one",
        "https://4khdhub.dad",
        "https://4khdhub.fans",
        "https://4khdhub.com",
    ],
}

#: Hosts/paths that mean "this mirror is parked/squatted/redirect-hijacked" — never select them.
_PARKED_HINTS = (
    "expireddomains", "sedo", "bodis", "parking", "/lander", "afternic",
    "dan.com", "hugedomains", "?subid1=", "?tkn=", "domain is parked",
    "explmclk.com", "ehajip.com", "1rka4.buzz", "fornosicilianoastoria",
    "8kbet.", "has moved to official domain",
)
_PARKED_HOST_RE = re.compile(r"^ww\d+\.", re.I)

_OK_TTL = 3600.0      # a resolved origin is good for an hour
_FAIL_TTL = 120.0     # remember a dead candidate briefly
_TIMEOUT = 10.0
_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)

#: key -> (expiry_ts, origin)
_cache: dict[str, tuple[float, str]] = {}


def _norm_origin(url: str) -> str:
    """Return ``scheme://host`` for a URL (drops path/query/trailing slash)."""
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    p = urlparse(url)
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc}"


def _is_parked(final_url: str, body: str = "") -> bool:
    host = urlparse(final_url or "").netloc or ""
    if _PARKED_HOST_RE.match(host):
        return True
    low_body = (body or "").lower()[:6000]
    if "window.location.replace" in low_body and len(body or "") < 2000:
        return True
    hay = (host + "/" + urlparse(final_url or "").path + "?" + urlparse(final_url or "").query).lower() + " " + low_body
    return any(h in hay for h in _PARKED_HINTS)


def _env_override(key: str) -> str:
    return _norm_origin(os.environ.get(f"{key.upper()}_BASE_URL", ""))


def _cached(key: str) -> str | None:
    ent = _cache.get(key)
    if ent and ent[0] > time.time():
        return ent[1]
    return None


def _store(key: str, origin: str, ttl: float) -> None:
    _cache[key] = (time.time() + ttl, origin)


def reset_cache() -> None:
    """Drop cached verdicts (used by tests / after a manual override change)."""
    _cache.clear()


def _filter_benched_candidates(cands: list[str]) -> list[str]:
    """Return unbenched candidates first, keeping benched ones as last resort."""
    try:
        from extractors import reliability as _rel
        unbenched = [c for c in cands if not _rel.is_host_benched(_norm_origin(c))]
        return unbenched or list(cands)
    except Exception:
        return list(cands)


def resolve_base_sync(key: str, candidates: list[str] | None = None, *, validate=None) -> str:
    """Blocking resolver (for extractors that run in a thread executor).

    Returns the live origin, or the first candidate as a last resort so callers
    never get an empty string.
    """
    cands = candidates or KNOWN_ALTERNATES.get(key) or []
    override = _env_override(key)
    if override:
        return override
    hit = _cached(key)
    if hit:
        return hit

    import requests
    from utils.cf_bypass import is_cloudflare_challenge
    ua = _DEFAULT_UA
    for cand in _filter_benched_candidates(cands):
        origin = _norm_origin(cand)
        if not origin:
            continue
        try:
            r = requests.get(origin, timeout=_TIMEOUT, allow_redirects=True,
                             headers={"User-Agent": ua}, proxies=requests_proxies(origin))
            if r.status_code in (403, 503) or is_cloudflare_challenge(r.status_code, r.text, r.headers):
                try:
                    from utils.proxy import create_scraper
                    sc = create_scraper()
                    r = sc.get(origin, timeout=_TIMEOUT, allow_redirects=True, proxies=requests_proxies(origin))
                except Exception:
                    pass
            final = _norm_origin(r.url) or origin
            if r.status_code == 200 and not _is_parked(r.url, r.text):
                if validate is not None and not validate(r.text, r.url):
                    log.debug("domains: %s candidate %s failed validation", key, origin)
                    continue
                if final != origin:
                    log.info("domains: %s moved %s → %s", key, origin, final)
                _store(key, final, _OK_TTL)
                return final
            log.debug("domains: %s candidate %s rejected (status=%s parked=%s)",
                      key, origin, r.status_code, _is_parked(r.url, r.text))
        except Exception as e:
            log.debug("domains: %s candidate %s probe failed: %s", key, origin, e)
    if cands:
        _store(key, _norm_origin(cands[0]), _FAIL_TTL)
        log.warning("domains: %s — no live candidate, falling back to %s", key, cands[0])
        return _norm_origin(cands[0])
    return ""


async def resolve_base_async(key: str, candidates: list[str] | None = None, *, validate=None) -> str:
    """Async resolver (for aiohttp-based callers, with CF-Bypass fallback)."""
    cands = candidates or KNOWN_ALTERNATES.get(key) or []
    override = _env_override(key)
    if override:
        return override
    hit = _cached(key)
    if hit:
        return hit

    import asyncio
    import aiohttp
    from utils.cf_bypass import is_cloudflare_challenge
    to = aiohttp.ClientTimeout(total=_TIMEOUT)
    ua = _DEFAULT_UA
    ordered_cands = _filter_benched_candidates(cands)
    try:
        async with aiohttp.ClientSession(timeout=to) as sess:
            for cand in ordered_cands:
                origin = _norm_origin(cand)
                if not origin:
                    continue
                try:
                    async with sess.get(origin, headers={"User-Agent": ua},
                                        allow_redirects=True, **aiohttp_proxy_kwargs(origin)) as r:
                        body = await r.text(errors="ignore")
                        final_url = str(r.url)
                        status = r.status
                        if status in (403, 503) or is_cloudflare_challenge(status, body, r.headers):
                            # Probe with CFBypassSession in executor so CF-protected sites still resolve
                            def _cf_probe(target: str):
                                from utils.proxy import create_scraper
                                sc = create_scraper()
                                resp = sc.get(target, timeout=_TIMEOUT, allow_redirects=True, proxies=requests_proxies(target))
                                return resp.status_code, str(resp.url), resp.text or ""
                            try:
                                loop = asyncio.get_running_loop()
                                status, final_url, body = await loop.run_in_executor(None, _cf_probe, origin)
                            except Exception as cfe:
                                log.debug("domains: %s CF probe failed for %s: %s", key, origin, cfe)
                        final = _norm_origin(final_url) or origin
                        if status == 200 and not _is_parked(final_url, body):
                            if validate is not None and not validate(body, final_url):
                                continue
                            if final != origin:
                                log.info("domains: %s moved %s → %s", key, origin, final)
                            _store(key, final, _OK_TTL)
                            return final
                except Exception as e:
                    log.debug("domains: %s candidate %s probe failed: %s", key, origin, e)
    except Exception as e:
        log.debug("domains: %s aiohttp session failed: %s", key, e)
    if cands:
        _store(key, _norm_origin(cands[0]), _FAIL_TTL)
        log.warning("domains: %s — no live candidate, falling back to %s", key, cands[0])
        return _norm_origin(cands[0])
    return ""


async def base_url_async(key: str, default: str, candidates: list[str] | None = None) -> str:
    """Async convenience: live origin for *key*, with *default* as ultimate fallback."""
    try:
        resolved = await resolve_base_async(key, candidates)
        return resolved or default
    except Exception as e:
        log.debug("domains: %s async resolution failed (%s), using default %s", key, e, default)
        return default


def base_url_sync(key: str, default: str, candidates: list[str] | None = None) -> str:
    """Convenience: live origin for *key*, with *default* as ultimate fallback."""
    try:
        resolved = resolve_base_sync(key, candidates)
        return resolved or default
    except Exception as e:
        log.debug("domains: %s resolution failed (%s), using default %s", key, e, default)
        return default


def live_base(obj, key: str, candidates: list[str] | None = None,
              default: str = "", attr: str = "_base_url") -> str:
    """Refresh ``obj.<attr>`` with the live origin for *key* and return it.

    Call this at the top of an extractor's network methods. It is cheap after
    the first call (the resolver caches for an hour) and never raises — on any
    problem the current value is kept, so behaviour only ever improves.
    """
    try:
        cur = getattr(obj, attr, "") or default
        resolved = base_url_sync(key, cur, candidates)
        if resolved and resolved != cur:
            setattr(obj, attr, resolved)
            log.info("%s: live base domain → %s", key, resolved)
        return getattr(obj, attr, cur)
    except Exception as e:
        log.debug("domains: live_base(%s) failed: %s", key, e)
        return getattr(obj, attr, default)


def cached_origins() -> dict[str, str]:
    """Return currently cached live origins (non-expired) for diagnostics."""
    now = time.time()
    return {k: v[1] for k, v in _cache.items() if v[0] > now}
