"""CF-Bypass client & drop-in requests.Session replacement for cloudscraper.

Uses ``https://cf-bypass.go.altare.global`` (configurable via ``CF_BYPASS_URL``)
authenticated with ``CF_BYPASS_API_KEY`` (sent as ``X-Api-Key``) to solve:
  - Cloudflare clearance challenges (``POST /solve/clearance/pass``)
  - Cloudflare Turnstile widgets (``POST /solve/turnstile/pass``)
  - Generic captcha / challenge families (``POST /solve``)
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from typing import Any
from urllib.parse import urlparse

import requests

log = logging.getLogger(__name__)

DEFAULT_CF_BYPASS_URL = "https://cf-bypass.go.altare.global"
_COOKIE_TTL_SECS = 900.0
_NOT_CHALLENGED_TTL_SECS = 300.0
_DEFAULT_TIMEOUT = 30

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,image/apng,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}

_CF_CHALLENGE_MARKERS = (
    "cf-browser-verification",
    "cf_chl_prog",
    "challenges.cloudflare.com/turnstile",
    "attention required! | cloudflare",
    "just a moment...",
    "__cf_chl_",
)

_CACHE_LOCK = threading.Lock()
# origin -> (expires_at, cookies_dict, user_agent)
_COOKIE_CACHE: dict[str, tuple[float, dict[str, str], str]] = {}
_ORIGIN_LOCKS: dict[str, threading.Lock] = {}


def get_cf_bypass_url() -> str:
    """Return the configured CF-Bypass service base URL (no trailing slash)."""
    configured = ""
    try:
        from config import Config
        configured = str(getattr(Config, "CF_BYPASS_URL", "") or "").strip()
    except Exception:
        pass
    raw = configured or os.environ.get("CF_BYPASS_URL", "").strip() or DEFAULT_CF_BYPASS_URL
    return raw.rstrip("/")


def get_cf_bypass_key() -> str:
    """Return the CF-Bypass API key from Config or environment."""
    configured = ""
    try:
        from config import Config
        configured = str(getattr(Config, "CF_BYPASS_API_KEY", "") or "").strip()
    except Exception:
        pass
    if configured:
        return configured
    for env_name in ("CF_BYPASS_API_KEY", "CF_BYPASS_KEY", "CF_BYPASS_AUTH_KEY"):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    return ""


def is_cf_bypass_configured() -> bool:
    return bool(get_cf_bypass_key())


def _origin_of(url: str) -> str:
    try:
        p = urlparse(url)
        if p.scheme and p.netloc:
            return f"{p.scheme}://{p.netloc}".lower()
    except Exception:
        pass
    return ""


def _origin_lock(origin: str) -> threading.Lock:
    with _CACHE_LOCK:
        lock = _ORIGIN_LOCKS.get(origin)
        if lock is None:
            lock = threading.Lock()
            _ORIGIN_LOCKS[origin] = lock
        return lock


def get_cached_cookies(url: str) -> dict[str, str]:
    """Return cached clearance cookies for *url*'s origin, or empty dict."""
    origin = _origin_of(url)
    if not origin:
        return {}
    with _CACHE_LOCK:
        ent = _COOKIE_CACHE.get(origin)
        if ent and ent[0] > time.time():
            return dict(ent[1])
        if ent:
            _COOKIE_CACHE.pop(origin, None)
    return {}


def get_cached_clearance(url: str) -> tuple[dict[str, str], str]:
    """Return ``(cookies, user_agent)`` cached for *url*'s origin."""
    origin = _origin_of(url)
    if not origin:
        return {}, ""
    with _CACHE_LOCK:
        ent = _COOKIE_CACHE.get(origin)
        if ent and ent[0] > time.time():
            return dict(ent[1]), ent[2]
        if ent:
            _COOKIE_CACHE.pop(origin, None)
    return {}, ""


def store_cached_cookies(
    url: str,
    cookies: dict[str, str],
    ttl: float = _COOKIE_TTL_SECS,
    user_agent: str = "",
) -> None:
    origin = _origin_of(url)
    if not origin:
        return
    with _CACHE_LOCK:
        _COOKIE_CACHE[origin] = (time.time() + ttl, dict(cookies), str(user_agent or "").strip())


def clear_cookie_cache(url: str = "") -> None:
    with _CACHE_LOCK:
        if not url:
            _COOKIE_CACHE.clear()
        else:
            _COOKIE_CACHE.pop(_origin_of(url), None)


def is_cloudflare_challenge(status_code: int, body: str = "", headers: Any = None) -> bool:
    """Detect whether an HTTP response is a Cloudflare challenge/interstitial."""
    if headers:
        try:
            mitigated = str(headers.get("cf-mitigated", "") or "").lower()
            if "challenge" in mitigated:
                return True
        except Exception:
            pass
    if status_code not in (403, 429, 503):
        return False
    low = (body or "").lower()[:12000]
    if any(m in low for m in _CF_CHALLENGE_MARKERS):
        return True
    if status_code in (403, 503) and "cloudflare" in low and ("ray id" in low or "enable cookies" in low):
        return True
    return False


def _auth_headers(api_key: str) -> dict[str, str]:
    return {
        "X-Api-Key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _safe_json(resp: requests.Response) -> dict[str, Any]:
    if not resp.content:
        return {}
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def solve_clearance_sync(url: str, *, timeout: int = 120, force: bool = False) -> dict[str, Any] | None:
    """Solve Cloudflare clearance for *url* via ``POST /solve/clearance/pass``."""
    api_key = get_cf_bypass_key()
    if not api_key or not url:
        return None
    origin = _origin_of(url)
    if not force and origin:
        cached = get_cached_cookies(url)
        if cached:
            return {"ok": True, "solved": True, "cookies": cached, "cached": True}

    lock = _origin_lock(origin or url)
    with lock:
        if not force and origin:
            cached = get_cached_cookies(url)
            if cached:
                return {"ok": True, "solved": True, "cookies": cached, "cached": True}

        endpoint = f"{get_cf_bypass_url()}/solve/clearance/pass"
        payload: dict[str, Any] = {"url": url, "timeout": timeout}
        try:
            resp = requests.post(
                endpoint,
                json=payload,
                headers=_auth_headers(api_key),
                timeout=min(max(timeout, 15), 180),
            )
            if resp.status_code == 401:
                log.warning("CF-Bypass API returned 401 Unauthorized — check CF_BYPASS_API_KEY in .env")
                return None
            data = _safe_json(resp)
            if not data:
                log.warning("CF-Bypass clearance HTTP %d for %s", resp.status_code, url[:70])
                return None
            cookies = data.get("cookies") if isinstance(data.get("cookies"), dict) else {}
            if data.get("cf_clearance") and "cf_clearance" not in cookies:
                cookies["cf_clearance"] = str(data["cf_clearance"])
            solved_ua = str(data.get("user_agent") or data.get("ua") or "").strip()
            if data.get("ok") and cookies:
                store_cached_cookies(url, cookies, _COOKIE_TTL_SECS, user_agent=solved_ua)
                log.info("CF-Bypass solved clearance for %s (%d cookie(s), %.2fs)",
                         origin or url[:60], len(cookies), float(data.get("elapsed") or 0.0))
                return data
            if data.get("status") == "not_challenged":
                store_cached_cookies(url, {}, _NOT_CHALLENGED_TTL_SECS, user_agent=solved_ua)
                return data
            log.debug("CF-Bypass clearance failed for %s: %s", url[:70], data.get("error") or resp.status_code)
            return data
        except Exception as e:
            log.warning("CF-Bypass clearance request error for %s: %s", url[:70], e)
            return None


async def solve_clearance(url: str, *, timeout: int = 120, force: bool = False) -> dict[str, Any] | None:
    """Async wrapper around :func:`solve_clearance_sync`."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None, lambda: solve_clearance_sync(url, timeout=timeout, force=force)
    )


def solve_turnstile_sync(
    url: str,
    sitekey: str = "",
    *,
    action: str = "",
    cdata: str = "",
    timeout: int = 120,
) -> str | None:
    """Solve a Cloudflare Turnstile widget via ``POST /solve/turnstile/pass``."""
    api_key = get_cf_bypass_key()
    if not api_key or (not url and not sitekey):
        return None
    endpoint = f"{get_cf_bypass_url()}/solve/turnstile/pass"
    payload: dict[str, Any] = {"timeout": timeout}
    if url:
        payload["url"] = url
    if sitekey:
        payload["sitekey"] = sitekey
    if action:
        payload["action"] = action
    if cdata:
        payload["cdata"] = cdata
    try:
        resp = requests.post(
            endpoint,
            json=payload,
            headers=_auth_headers(api_key),
            timeout=min(max(timeout, 15), 180),
        )
        if resp.status_code == 401:
            log.warning("CF-Bypass API returned 401 Unauthorized — check CF_BYPASS_API_KEY in .env")
            return None
        data = _safe_json(resp)
        if data.get("ok") and data.get("token"):
            log.info("CF-Bypass solved Turnstile for %s (%.2fs)",
                     url[:60] or sitekey, float(data.get("elapsed") or 0.0))
            return str(data["token"])
        log.debug("CF-Bypass Turnstile failed for %s: %s", url[:60], data.get("error") if isinstance(data, dict) else resp.status_code)
    except Exception as e:
        log.warning("CF-Bypass Turnstile request error for %s: %s", url[:60], e)
    return None


async def solve_turnstile(
    url: str,
    sitekey: str = "",
    *,
    action: str = "",
    cdata: str = "",
    timeout: int = 120,
) -> str | None:
    """Async wrapper around :func:`solve_turnstile_sync`."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        lambda: solve_turnstile_sync(url, sitekey, action=action, cdata=cdata, timeout=timeout),
    )


def solve_generic_sync(
    url: str,
    *,
    kind: str = "",
    sitekey: str = "",
    timeout: int = 120,
) -> dict[str, Any] | None:
    """Solve a generic challenge/captcha via ``POST /solve``."""
    api_key = get_cf_bypass_key()
    if not api_key or not url:
        return None
    endpoint = f"{get_cf_bypass_url()}/solve"
    payload: dict[str, Any] = {"url": url, "timeout": timeout}
    if kind:
        payload["type"] = kind
    if sitekey:
        payload["sitekey"] = sitekey
    try:
        resp = requests.post(
            endpoint,
            json=payload,
            headers=_auth_headers(api_key),
            timeout=min(max(timeout, 15), 180),
        )
        if resp.status_code == 401:
            log.warning("CF-Bypass API returned 401 Unauthorized — check CF_BYPASS_API_KEY in .env")
            return None
        data = _safe_json(resp)
        return data or None
    except Exception as e:
        log.warning("CF-Bypass generic solve error for %s: %s", url[:60], e)
        return None


async def solve_generic(
    url: str,
    *,
    kind: str = "",
    sitekey: str = "",
    timeout: int = 120,
) -> dict[str, Any] | None:
    """Async wrapper around :func:`solve_generic_sync`."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        lambda: solve_generic_sync(url, kind=kind, sitekey=sitekey, timeout=timeout),
    )


async def check_health() -> dict[str, Any]:
    """Check CF-Bypass API reachability and auth key validity."""
    base = get_cf_bypass_url()
    key = get_cf_bypass_key()
    try:
        import aiohttp
        timeout = aiohttp.ClientTimeout(total=5, connect=3)
        t0 = time.perf_counter()
        headers = {"X-Api-Key": key} if key else {}
        route = "/health" if key else "/healthz"
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.get(f"{base}{route}", headers=headers) as resp:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                return {
                    "ok": resp.status == 200,
                    "configured": bool(key),
                    "auth_ok": resp.status == 200 if key else None,
                    "status": resp.status,
                    "url": base,
                    "ms": ms,
                }
    except Exception as e:
        return {
            "ok": False,
            "configured": bool(key),
            "auth_ok": False if key else None,
            "error": str(e)[:60],
            "url": base,
            "ms": 0.0,
        }


class CFBypassSession(requests.Session):
    """Drop-in ``requests.Session`` replacement for ``cloudscraper``.

    Uses browser-like headers, shares cached clearance cookies per origin, and
    transparently calls ``/solve/clearance/pass`` when a Cloudflare challenge
    interstitial is detected and ``CF_BYPASS_API_KEY`` is configured.
    """

    def __init__(self, **kwargs):
        super().__init__()
        self.headers.update(_DEFAULT_HEADERS)
        self.proxies = {}

    def _apply_cached_cookies(self, url: str) -> None:
        cached, solved_ua = get_cached_clearance(url)
        if solved_ua:
            self.headers["User-Agent"] = solved_ua
        if not cached:
            return
        host = urlparse(url).hostname or ""
        for k, v in cached.items():
            if k not in self.cookies:
                self.cookies.set(k, v, domain=host)

    def _apply_clearance_result(self, target_url: str, solved: dict[str, Any] | None) -> bool:
        cookies = (solved or {}).get("cookies") if isinstance(solved, dict) else None
        solved_ua = str((solved or {}).get("user_agent") or (solved or {}).get("ua") or "").strip() if isinstance(solved, dict) else ""
        if solved_ua:
            self.headers["User-Agent"] = solved_ua
        if not cookies:
            return False
        host = urlparse(target_url).hostname or ""
        for k, v in cookies.items():
            self.cookies.set(k, v, domain=host)
        return True

    def request(self, method: str, url: str, *args, **kwargs):
        kwargs.setdefault("timeout", _DEFAULT_TIMEOUT)
        self._apply_cached_cookies(url)
        resp = super().request(method, url, *args, **kwargs)
        if is_cloudflare_challenge(resp.status_code, resp.text, resp.headers) and is_cf_bypass_configured():
            target_url = str(getattr(resp, "url", "") or url)
            solved = solve_clearance_sync(target_url, force=True)
            if self._apply_clearance_result(target_url, solved):
                if target_url != url:
                    self._apply_clearance_result(url, solved)
                resp = super().request(method, url, *args, **kwargs)
        return resp
