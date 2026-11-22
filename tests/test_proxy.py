"""Offline regression tests for shared HTTP proxy support."""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import utils.proxy as proxy


PROXY_URL = "http://user%40example:p%40ss@proxy.example:8080"


@pytest.fixture(autouse=True)
def clean_proxy_environment(monkeypatch):
    from config import Config

    monkeypatch.setattr(Config, "PROXY_URL", "")
    for key in (
        "PROXY_URL", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
        "NO_PROXY", "no_proxy",
    ):
        monkeypatch.delenv(key, raising=False)


def enable_proxy(monkeypatch):
    from config import Config

    monkeypatch.setattr(Config, "PROXY_URL", PROXY_URL)


def test_aiohttp_and_requests_receive_authenticated_proxy(monkeypatch):
    enable_proxy(monkeypatch)

    assert proxy.aiohttp_proxy_kwargs("https://media.example/video.m3u8") == {
        "proxy": PROXY_URL,
    }
    assert proxy.requests_proxies("https://media.example/video.m3u8") == {
        "http": PROXY_URL,
        "https": PROXY_URL,
    }


def test_proxy_disabled_and_local_bypass(monkeypatch):
    assert proxy.aiohttp_proxy_kwargs("https://media.example") == {}
    assert proxy.requests_proxies() == {}
    assert proxy.playwright_proxy() is None

    enable_proxy(monkeypatch)
    assert proxy.aiohttp_proxy_kwargs("http://127.0.0.1:4030/api") == {}
    assert proxy.requests_proxies("http://localhost:27017") == {}


def test_mtproto_proxy_is_handed_to_the_mtproto_client(monkeypatch):
    # HTTP libraries read HTTP_PROXY themselves, but Pyrogram/WZGram's MTProto
    # connection ignores those variables and needs proxy= passed explicitly.
    assert proxy.mtproto_proxy() is None

    enable_proxy(monkeypatch)
    assert proxy.mtproto_proxy() == PROXY_URL


def test_all_telegram_clients_receive_the_mtproto_proxy(monkeypatch):
    pytest.importorskip("aiohttp")
    pytest.importorskip("cloudscraper")
    enable_proxy(monkeypatch)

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
    assert created[0]["proxy"] == PROXY_URL


def test_no_proxy_suffix_is_honoured(monkeypatch):
    enable_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", ".example.com,api.other.test")

    assert proxy.aiohttp_proxy_kwargs("https://cdn.example.com/file") == {}
    assert proxy.aiohttp_proxy_kwargs("https://api.other.test/file") == {}
    assert proxy.aiohttp_proxy_kwargs("https://example.net/file") == {
        "proxy": PROXY_URL,
    }


def test_cloudscraper_uses_shared_proxy(monkeypatch):
    enable_proxy(monkeypatch)
    calls = []
    created = SimpleNamespace(proxies={})

    def create_scraper(**kwargs):
        calls.append(kwargs)
        return created

    monkeypatch.setitem(
        sys.modules, "cloudscraper", SimpleNamespace(create_scraper=create_scraper)
    )
    result = proxy.create_scraper(browser={"browser": "chrome"})

    # Proxies are assigned after construction: requests 2.34 no longer accepts
    # keyword arguments on Session.__init__.
    assert calls == [{"browser": {"browser": "chrome"}}]
    assert result is created
    assert created.proxies == {"http": PROXY_URL, "https": PROXY_URL}


def test_cloudscraper_without_proxy_leaves_proxies_empty(monkeypatch):
    created = SimpleNamespace(proxies={})

    monkeypatch.setitem(
        sys.modules, "cloudscraper",
        SimpleNamespace(create_scraper=lambda **kwargs: created),
    )
    proxy.create_scraper()

    assert created.proxies == {}


def test_playwright_credentials_are_decoded_not_embedded_in_server(monkeypatch):
    enable_proxy(monkeypatch)

    assert proxy.playwright_proxy() == {
        "server": "http://proxy.example:8080",
        "username": "user@example",
        "password": "p@ss",
        "bypass": "localhost,127.0.0.1,::1,mongo,vidstream-api",
    }


def test_playwright_honours_custom_bypass_rules(monkeypatch):
    enable_proxy(monkeypatch)
    monkeypatch.setenv("NO_PROXY", ".example.com,api.other.test")

    assert proxy.playwright_proxy()["bypass"].startswith(
        ".example.com,api.other.test,localhost"
    )


def test_subprocess_environment_and_safe_log_label(monkeypatch):
    enable_proxy(monkeypatch)

    env = proxy.proxy_environment({})
    assert env["HTTP_PROXY"] == PROXY_URL
    assert env["HTTPS_PROXY"] == PROXY_URL
    assert "127.0.0.1" in env["NO_PROXY"]
    assert proxy.safe_proxy_label() == "http://proxy.example:8080"
    assert "p%40ss" not in proxy.safe_proxy_label()


def test_shared_http_client_forwards_proxy_on_individual_requests(monkeypatch):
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
    assert session.get.call_args.kwargs["proxy"] == PROXY_URL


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
