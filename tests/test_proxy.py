"""Offline regression tests for the Telegram-only proxy configuration.

``MTPROTO_PROXY`` is the only proxy setting: it is handed to the
Pyrogram/WZGram ``Client`` and nothing else.  Every HTTP consumer
(aiohttp, cloudscraper, Playwright, FFmpeg, MongoDB) goes direct.
"""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import utils.proxy as proxy


HTTP_PROXY_URL = "http://user%40example:p%40ss@proxy.example:8080"
SOCKS_PROXY_URL = "socks5://user:pass@proxy.example:1080"
MTPROXY_LINK = (
    "https://t.me/proxy?server=mtproxy.example.com&port=443"
    "&secret=ee1234567890abcdef1234567890abcdef"
)


@pytest.fixture(autouse=True)
def clean_proxy_environment(monkeypatch):
    from config import Config

    monkeypatch.setattr(Config, "MTPROTO_PROXY", "")
    for key in (
        "MTPROTO_PROXY", "PROXY_URL", "HTTP_PROXY", "HTTPS_PROXY",
        "http_proxy", "https_proxy", "NO_PROXY", "no_proxy",
    ):
        monkeypatch.delenv(key, raising=False)


def enable_proxy(monkeypatch, value: str = HTTP_PROXY_URL):
    from config import Config

    monkeypatch.setattr(Config, "MTPROTO_PROXY", value)


# ── The one proxy that matters ───────────────────────────────────────────────


def test_mtproto_proxy_is_none_when_unset():
    assert proxy.mtproto_proxy() is None
    assert proxy.safe_mtproto_proxy_label() == ""


@pytest.mark.parametrize("value", [HTTP_PROXY_URL, SOCKS_PROXY_URL, MTPROXY_LINK])
def test_mtproto_proxy_passes_every_supported_format_through(monkeypatch, value):
    enable_proxy(monkeypatch, value)
    assert proxy.mtproto_proxy() == value


def test_mtproto_proxy_falls_back_to_the_environment(monkeypatch):
    monkeypatch.setenv("MTPROTO_PROXY", SOCKS_PROXY_URL)
    assert proxy.mtproto_proxy() == SOCKS_PROXY_URL


def test_safe_label_hides_credentials():
    from config import Config

    original = getattr(Config, "MTPROTO_PROXY", "")
    try:
        Config.MTPROTO_PROXY = HTTP_PROXY_URL
        label = proxy.safe_mtproto_proxy_label()
        assert label == "http://proxy.example:8080"
        assert "p%40ss" not in label
        assert "user" not in label

        Config.MTPROTO_PROXY = SOCKS_PROXY_URL
        assert proxy.safe_mtproto_proxy_label() == "socks5://proxy.example:1080"

        Config.MTPROTO_PROXY = MTPROXY_LINK
        assert proxy.safe_mtproto_proxy_label() == "mtproxy://mtproxy.example.com:443"
    finally:
        Config.MTPROTO_PROXY = original


def test_all_telegram_clients_receive_the_mtproto_proxy(monkeypatch):
    pytest.importorskip("aiohttp")
    pytest.importorskip("cloudscraper")
    enable_proxy(monkeypatch, MTPROXY_LINK)

    import bot.app as app_mod

    created = []

    # A factory keeps every handler-registration call working while still
    # recording the kwargs create_app() passed to the constructor.
    def recording_client(*args, **kwargs):
        created.append(kwargs)
        return MagicMock()

    monkeypatch.setattr(app_mod, "Client", recording_client)

    app_mod.create_app()

    assert len(created) == 1
    assert created[0]["proxy"] == MTPROXY_LINK


# ── Everything else is direct ────────────────────────────────────────────────


def test_non_telegram_traffic_never_uses_a_proxy(monkeypatch):
    enable_proxy(monkeypatch)

    assert proxy.get_proxy_url() == ""
    assert proxy.aiohttp_proxy_kwargs("https://media.example/video.m3u8") == {}
    assert proxy.requests_proxies("https://media.example/video.m3u8") == {}
    assert proxy.playwright_proxy() is None
    assert proxy.safe_proxy_label() == ""
    assert proxy.should_bypass_proxy("https://media.example/file") is True


def test_cloudscraper_is_built_without_proxies(monkeypatch):
    enable_proxy(monkeypatch)
    calls = []
    created = SimpleNamespace(proxies={})

    def create_scraper(**kwargs):
        calls.append(kwargs)
        return created

    monkeypatch.setitem(
        sys.modules,
        "cloudscraper",
        SimpleNamespace(create_scraper=create_scraper),
    )
    result = proxy.create_scraper(browser={"browser": "chrome"})

    assert calls == [{"browser": {"browser": "chrome"}}]
    assert result is created
    assert created.proxies == {}


def test_subprocess_environment_has_no_proxy_variables(monkeypatch):
    enable_proxy(monkeypatch)

    base = {"PATH": "/usr/bin"}
    env = proxy.proxy_environment(base)
    assert env == {"PATH": "/usr/bin"}

    inherited = proxy.proxy_environment()
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        assert key not in inherited


def test_requests_session_configuration_is_a_noop(monkeypatch):
    enable_proxy(monkeypatch)

    session = MagicMock()
    assert proxy.configure_requests_session(session) is session
    assert not session.proxies.update.called


def test_http_client_does_not_forward_a_proxy(monkeypatch):
    pytest.importorskip("aiohttp")
    pytest.importorskip("cloudscraper")
    enable_proxy(monkeypatch)
    from utils.http import HTTPClient

    response = MagicMock()
    response.text = AsyncMock(return_value="ok")
    request_context = MagicMock()
    request_context.__aenter__ = AsyncMock(return_value=response)
    request_context.__aexit__ = AsyncMock(return_value=None)
    session = MagicMock()
    session.closed = False
    session.get.return_value = request_context

    async def run():
        client = HTTPClient()
        client._session = session
        client._cloudscraper = MagicMock()
        assert await client.get_no_cache("https://media.example/file") == "ok"

    asyncio.run(run())
    assert "proxy" not in session.get.call_args.kwargs


def test_http_client_session_constructor_has_no_invalid_proxy_argument(monkeypatch):
    pytest.importorskip("aiohttp")
    pytest.importorskip("cloudscraper")
    from utils.http import HTTPClient

    session = MagicMock()
    session.closed = False
    session.close = AsyncMock()

    async def run():
        client = HTTPClient()
        with patch("utils.http.aiohttp.ClientSession", return_value=session) as constructor:
            with patch("utils.http.create_scraper", return_value=MagicMock()):
                await client.start()
        assert "proxy" not in constructor.call_args.kwargs
        await client.close()

    asyncio.run(run())
