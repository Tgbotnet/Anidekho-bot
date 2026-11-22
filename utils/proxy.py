"""Shared HTTP proxy configuration for clients, browsers and download tools.

Set ``PROXY_URL`` to an authenticated HTTP(S) proxy URL, for example
``http://username:password@proxy.example:8080``. HTTP clients pick it up from
``HTTP_PROXY``/``HTTPS_PROXY``; Telegram MTProto needs it passed explicitly
(see :func:`mtproto_proxy`). MongoDB connections do not use this HTTP proxy.
"""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit
from urllib.request import proxy_bypass

_DEFAULT_NO_PROXY = ("localhost", "127.0.0.1", "::1", "mongo", "vidstream-api")


def get_proxy_url() -> str:
    """Return the configured HTTP(S) proxy without ever logging its secrets."""
    configured = ""
    try:
        from config import Config
        configured = str(getattr(Config, "PROXY_URL", "") or "").strip()
    except (ImportError, AttributeError):
        pass
    return configured or (
        os.environ.get("PROXY_URL")
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
        or ""
    ).strip()


def mtproto_proxy() -> str | None:
    """Return the proxy Pyrogram/WZGram should dial Telegram's MTProto through.

    HTTP clients pick the proxy up from ``HTTP_PROXY`` themselves, but the
    MTProto connection does not read those variables, so it has to be handed
    in explicitly via ``Client(proxy=...)``. Telegram DCs are never local, so
    NO_PROXY never applies here.

    Returns ``None`` when no proxy is configured, which makes the client
    connect directly.
    """
    return get_proxy_url() or None


def _no_proxy_entries(env: dict[str, str] | None = None) -> list[str]:
    """Return configured bypass rules plus mandatory container-local hosts."""
    source = os.environ if env is None else env
    configured = source.get("NO_PROXY") or source.get("no_proxy") or ""
    entries = [entry.strip() for entry in configured.split(",") if entry.strip()]
    for host in _DEFAULT_NO_PROXY:
        if host not in entries:
            entries.append(host)
    return entries


def should_bypass_proxy(url: str) -> bool:
    """Apply NO_PROXY/no_proxy and always keep container-local traffic direct."""
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if not host:
        return True
    if host in _DEFAULT_NO_PROXY:
        return True
    try:
        return proxy_bypass(host)
    except Exception:
        return False


def aiohttp_proxy_kwargs(url: str) -> dict[str, str]:
    """Build per-request aiohttp options (proxy is not a ClientSession option)."""
    proxy = get_proxy_url()
    if proxy and not should_bypass_proxy(url):
        return {"proxy": proxy}
    return {}


def requests_proxies(url: str | None = None) -> dict[str, str]:
    """Build a requests/cloudscraper proxy map, respecting NO_PROXY for a URL."""
    proxy = get_proxy_url()
    if not proxy or (url and should_bypass_proxy(url)):
        return {}
    return {"http": proxy, "https": proxy}


def configure_requests_session(session: Any) -> Any:
    """Apply the shared proxy to an existing requests-compatible session."""
    session.proxies.update(requests_proxies())
    return session


def create_scraper(**kwargs):
    """Create cloudscraper with the same proxy configuration as other clients."""
    import cloudscraper

    # requests 2.34 dropped keyword arguments from Session.__init__, so
    # proxies has to be assigned after construction rather than passed in.
    scraper = cloudscraper.create_scraper(**kwargs)
    proxies = requests_proxies()
    if proxies:
        scraper.proxies.update(proxies)
    return scraper


def playwright_proxy() -> dict[str, str] | None:
    """Convert PROXY_URL into Playwright's credential-separated proxy format."""
    proxy = get_proxy_url()
    if not proxy:
        return None
    parsed = urlsplit(proxy)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("PROXY_URL must be http://[username:password@]host:port")
    result = {
        "server": urlunsplit((parsed.scheme, parsed.hostname + (
            f":{parsed.port}" if parsed.port else ""
        ), "", "", ""))
    }
    if parsed.username is not None:
        result["username"] = unquote(parsed.username)
    if parsed.password is not None:
        result["password"] = unquote(parsed.password)
    result["bypass"] = ",".join(_no_proxy_entries())
    return result


def proxy_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """Create a subprocess environment for FFmpeg and other HTTP downloaders."""
    env = dict(os.environ if base is None else base)
    proxy = get_proxy_url()
    if proxy:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env[key] = proxy
        no_proxy = ",".join(_no_proxy_entries(env))
        env["NO_PROXY"] = no_proxy
        env["no_proxy"] = no_proxy
    return env


def safe_proxy_label() -> str:
    """Return a credential-free proxy label suitable for startup logs."""
    proxy = get_proxy_url()
    if not proxy:
        return ""
    try:
        parsed = urlsplit(proxy)
        return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], "", "", ""))
    except Exception:
        return "configured (invalid URL)"
