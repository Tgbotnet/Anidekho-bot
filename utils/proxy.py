"""Proxy configuration for the Telegram MTProto connection.

``MTPROTO_PROXY`` is the **only** proxy setting.  It is used exclusively for
the Telegram MTProto connection (``Client(proxy=...)``).  Every other outbound
request (aiohttp, cloudscraper, Playwright, FFmpeg …) goes direct.

Supported formats (all handled natively by WZGram/Pyrogram):

* HTTP  — ``http://user:pass@host:port``
* SOCKS5 — ``socks5://user:pass@host:port``
* MTProto proxy share link —
  ``https://t.me/proxy?server=host&port=443&secret=ee...``

MongoDB connections never use this proxy.
"""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit


# ---------------------------------------------------------------------------
# Telegram MTProto proxy (the only proxy the bot uses)
# ---------------------------------------------------------------------------

def _get_mtproto_proxy_raw() -> str:
    """Return the raw ``MTPROTO_PROXY`` value from Config or env."""
    configured = ""
    try:
        from config import Config
        configured = str(getattr(Config, "MTPROTO_PROXY", "") or "").strip()
    except (ImportError, AttributeError):
        pass
    return configured or os.environ.get("MTPROTO_PROXY", "").strip()


def mtproto_proxy() -> str | None:
    """Return the proxy for Pyrogram/WZGram ``Client(proxy=...)``.

    Supports HTTP, SOCKS5, and MTProto proxy URLs/links.
    Returns ``None`` when no proxy is configured (direct connection).
    """
    return _get_mtproto_proxy_raw() or None


def safe_mtproto_proxy_label() -> str:
    """Return a credential-free label for startup logs."""
    raw = _get_mtproto_proxy_raw()
    if not raw:
        return ""
    # MTProto share link
    if "t.me/proxy" in raw or "tg://proxy" in raw:
        try:
            params = parse_qs(urlsplit(raw).query)
            server = params.get("server", ["?"])[0]
            port = params.get("port", ["?"])[0]
            return f"mtproxy://{server}:{port}"
        except Exception:
            return "mtproxy (configured)"
    # HTTP / SOCKS URL — strip credentials
    try:
        parsed = urlsplit(raw)
        return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], "", "", ""))
    except Exception:
        return "configured"


# ---------------------------------------------------------------------------
# Stubs for non-Telegram HTTP traffic (all go direct — no proxy)
#
# These functions are imported by ~25 modules (extractors, downloader,
# anilist, http client …).  They stay here so those imports don't break,
# but they always return empty/None since the bot no longer proxies
# non-Telegram traffic.
# ---------------------------------------------------------------------------

def get_proxy_url() -> str:
    """Return the HTTP(S) proxy URL for non-Telegram traffic.

    Always returns empty — the bot only proxies the Telegram connection.
    Kept for import compatibility.
    """
    return ""


def aiohttp_proxy_kwargs(url: str) -> dict[str, str]:
    """Per-request aiohttp proxy kwargs.  Always empty (direct)."""
    return {}


def requests_proxies(url: str | None = None) -> dict[str, str]:
    """requests/cloudscraper proxy dict.  Always empty (direct)."""
    return {}


def should_bypass_proxy(url: str) -> bool:
    """Whether a URL should bypass the proxy.  Always True (no proxy)."""
    return True


def configure_requests_session(session: Any) -> Any:
    """No-op — no proxy to apply."""
    return session


def create_scraper(**kwargs):
    """Create a CFBypassSession instance (replaces cloudscraper, no proxy)."""
    from utils.cf_bypass import CFBypassSession
    return CFBypassSession(**kwargs)


def playwright_proxy() -> dict[str, str] | None:
    """Playwright proxy config.  Always None (direct)."""
    return None


def proxy_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """Subprocess environment for FFmpeg / downloaders.  No proxy vars set."""
    return dict(os.environ if base is None else base)


def safe_proxy_label() -> str:
    """HTTP proxy label for logs.  Always empty (no HTTP proxy)."""
    return ""
