"""Tests for /connect hub, upgraded dark-cinematic UI screens, and upgraded sources."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.source_config import BROWSE_SOURCES, SOURCE_CATALOG
from bot.telegram.types import Message
from config.settings import settings


# ── 1. /connect Hub & Interactive Flows ──────────────────────────────────


@pytest.mark.anyio
async def test_connect_hub_renders_and_handles_callbacks():
    from bot.handlers.connect import (
        _render_connect_home,
        _render_channels_hub,
        _render_bots_hub,
        _render_userbot_hub,
        _render_apis_hub,
        connect_callback,
    )

    fake_db = MagicMock()
    fake_db.get_main_channel = AsyncMock(return_value=-100111)
    fake_db.get_dump_channel = AsyncMock(return_value=-100222)
    fake_db.get_fsub_channel = AsyncMock(return_value=-100333)
    fake_db.get_fsub_mod = AsyncMock(return_value=True)
    fake_db.get_ongoing_channel = AsyncMock(return_value=-100444)
    fake_db.get_config = AsyncMock(return_value=None)
    fake_db.set_config = AsyncMock()
    fake_db.list_channel_mappings = AsyncMock(return_value=[{"series_slug": "naruto", "channel_id": -100555}])

    fake_client = MagicMock()
    fake_client.get_me = AsyncMock(return_value=SimpleNamespace(username="TestMainBot"))

    with (
        patch("bot.database.db", fake_db),
        patch("bot.handlers.connect._probe_vidstream_api", AsyncMock(return_value={"ok": True, "ms": 4.2, "url": "http://localhost:4030"})),
        patch("bot.health.get_database_health", AsyncMock(return_value={"is_connected": True, "latency_ms": 3.5})),
        patch("bot.source_config.get_default_source", AsyncMock(return_value="4KHDHub")),
    ):
        screen, markup = await _render_connect_home(fake_client)
        assert "CONNECTHUB" in screen.text.replace(" ", "")
        assert "<h1>🔌 Connect Hub</h1>" in screen.rich_text
        cbs = [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]
        assert {"conn:channels", "conn:bots", "conn:userbot", "conn:apis", "conn:probe_sources"}.issubset(cbs)

        ch_screen, ch_markup = await _render_channels_hub()
        assert "-100222" in ch_screen.text
        assert any(b.callback_data == "conn:prompt:dump" for row in ch_markup.inline_keyboard for b in row)

        bots_screen, _ = await _render_bots_hub(fake_client)
        assert "@TestMainBot" in bots_screen.text

        ub_screen, _ = await _render_userbot_hub()
        assert "USERBOTSESSION" in ub_screen.text.replace(" ", "")
        assert "Userbot" in ub_screen.rich_text

        api_screen, _ = await _render_apis_hub()
        assert "VidStream API" in api_screen.text

        # Non-owner blocked on connect_callback
        non_owner_q = MagicMock()
        non_owner_q.from_user = SimpleNamespace(id=999999999)
        non_owner_q.data = "conn:home"
        non_owner_q.answer = AsyncMock()
        await connect_callback(fake_client, non_owner_q)
        non_owner_q.answer.assert_awaited_once()
        assert "Owner" in non_owner_q.answer.await_args.args[0]


@pytest.mark.anyio
async def test_connect_input_flow_updates_channel_and_deletes_secrets():
    from bot.handlers.connect import (
        _start_prompt,
        cancel_connect_input,
        handle_connect_input,
        has_pending_connect_input,
    )

    owner_id = settings.bot.owner_id
    cancel_connect_input(owner_id)

    _start_prompt(owner_id, "dump")
    assert has_pending_connect_input(owner_id)

    fake_db = MagicMock()
    fake_db.set_dump_channel = AsyncMock()

    msg = MagicMock(spec=Message)
    msg.from_user = SimpleNamespace(id=owner_id)
    msg.text = "-1009876543210"
    msg.reply_text = AsyncMock()
    msg.delete = AsyncMock()

    with patch("bot.database.db", fake_db):
        consumed = await handle_connect_input(MagicMock(), msg)
    assert consumed is True
    assert not has_pending_connect_input(owner_id)
    fake_db.set_dump_channel.assert_awaited_once_with(-1009876543210)
    msg.delete.assert_not_called()

    # Secret prompt (addbot) must delete the incoming token message
    _start_prompt(owner_id, "addbot")
    secret_msg = MagicMock(spec=Message)
    secret_msg.from_user = SimpleNamespace(id=owner_id)
    secret_msg.text = "123456:FAKE_TOKEN 1080p"
    secret_msg.reply_text = AsyncMock()
    secret_msg.delete = AsyncMock()

    fake_cbm = MagicMock()
    fake_cbm.add_bot = AsyncMock(return_value={"username": "Worker1080Bot", "bot_id": 123456, "quality": "1080p"})

    with patch("bot.child_bots.child_bot_manager", fake_cbm):
        consumed = await handle_connect_input(MagicMock(), secret_msg)
    assert consumed is True
    secret_msg.delete.assert_awaited_once()
    fake_cbm.add_bot.assert_awaited_once_with("123456:FAKE_TOKEN", quality="1080p")


# ── 2. Upgraded UI Screens & Keyboards ───────────────────────────────────


def test_browse_sources_covers_all_10_and_marks_default():
    from bot.keyboards import browse_source_menu, main_menu

    assert len(BROWSE_SOURCES) == len(SOURCE_CATALOG) == 10
    names = {n for n, _, _ in BROWSE_SOURCES}
    assert "RareAnimes" in names
    assert "ToonAnime" in names

    markup = browse_source_menu(BROWSE_SOURCES, default_source="4KHDHub")
    labels = [btn.text for row in markup.inline_keyboard for btn in row]
    assert any("4KHDHub ★" in lbl for lbl in labels)

    mm = main_menu()
    mm_cbs = [btn.callback_data for row in mm.inline_keyboard for btn in row if btn.callback_data]
    assert "bs:menu" in mm_cbs
    assert "sch:today:1" in mm_cbs


@pytest.mark.anyio
async def test_source_command_and_callback_switch_default():
    from bot.handlers.admin import cmd_source, source_callback

    owner_id = settings.bot.owner_id
    msg = MagicMock()
    msg.from_user = SimpleNamespace(id=owner_id)
    msg.text = "/source"
    msg.reply_text = AsyncMock()

    with patch("bot.source_config.get_default_source", AsyncMock(return_value="4KHDHub")):
        await cmd_source(MagicMock(), msg)
    msg.reply_text.assert_awaited_once()
    markup = msg.reply_text.await_args.kwargs["reply_markup"]
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]
    assert "src:set:AnimeDrive" in cbs
    assert "conn:probe_sources" in cbs

    query = MagicMock()
    query.from_user = SimpleNamespace(id=owner_id)
    query.data = "src:set:AnimeDrive"
    query.answer = AsyncMock()
    query.message = MagicMock()
    query.message.edit_text = AsyncMock()

    with patch("bot.source_config.set_default_source", AsyncMock(return_value="AnimeDrive")) as mock_set:
        await source_callback(MagicMock(), query)
    mock_set.assert_awaited_once_with("AnimeDrive")
    query.answer.assert_awaited_once()


def test_modern_schedule_screen_has_dark_cinematic_layout():
    from bot.handlers.schedule import _build_modern_schedule_markup, _format_modern_schedule_screen

    items = [{
        "source": "animedubhindi",
        "title": "Solo Leveling",
        "season": "Season 2",
        "episode": 4,
        "day": "Saturday",
        "time": "08:30 PM",
        "audio": "Hindi Dub",
    }]
    screen, pages = _format_modern_schedule_screen(items, mode="today", page=1)
    assert pages == 1
    assert "Solo Leveling" in screen.text
    assert "╔" not in screen.text
    assert "<h1>" in screen.rich_text

    markup = _build_modern_schedule_markup("week", page=1, total_pages=2, selected_day=2)
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]
    assert "sch:week:2:1" in cbs
    assert "sch:today:1" in cbs
    assert "sch:upcoming:1" in cbs


@pytest.mark.anyio
async def test_settings_panel_removes_retired_dead_toggles():
    from bot.handlers.settings import _render_settings_screen

    fake_db = MagicMock()
    fake_db.get_fsub_mod = AsyncMock(return_value=True)
    fake_db.get_auto_thumb = AsyncMock(return_value=True)
    fake_db.get_auto_schedule_post = AsyncMock(return_value=False)
    fake_db.get_auto_search = AsyncMock(return_value=True)
    fake_db.get_enable_custom_emoji = AsyncMock(return_value=False)
    fake_db.get_upload_mode = AsyncMock(return_value="video")

    with patch("bot.source_config.get_default_source", AsyncMock(return_value="4KHDHub")):
        screen, markup = await _render_settings_screen(fake_db)

    cbs = {b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data}
    assert "conn:home" in cbs
    assert "conn:sources:1" in cbs
    assert "set_toggle:start_style" not in cbs
    assert "set_toggle:thumb_template" not in cbs
    assert "<h1>⚙️ Settings Panel</h1>" in screen.rich_text


# ── 3. Upgraded Sources, Domains, Shortener & Reliability ────────────────


def test_domains_detects_moved_and_ad_hijack_pages():
    from extractors.domains import KNOWN_ALTERNATES, _is_parked

    assert KNOWN_ALTERNATES["animedrive"][0] == "https://animedrive.in"
    assert KNOWN_ALTERNATES["rareanimes"][0] == "https://www.rareanimes.foo"
    assert _is_parked("https://animedrive.cc/", "<title>AnimeDrive Has Moved to Official Domain AnimeDrive.in</title>")
    assert _is_parked("https://ehajip.com/fk?dat=abc", "<html></html>")
    assert _is_parked("https://toonanime.cc/", "<script>window.location.replace('https://x.com')</script>")
    assert not _is_parked("https://animedrive.in/", "<title>AnimeDrive | Best Site</title>")


@pytest.mark.anyio
async def test_rareanimes_and_toonanime_implement_get_recent():
    from extractors.rareanimes import rareanimes

    sample_html = """
    <html><body>
      <article>
        <h2 class="entry-title"><a href="https://www.rareanimes.foo/naruto-s1/">Naruto Season 1 Hindi</a></h2>
        <img data-src="https://www.rareanimes.foo/poster.jpg" />
      </article>
    </body></html>
    """
    fake_resp = SimpleNamespace(status_code=200, text=sample_html)
    fake_scraper = MagicMock()
    fake_scraper.get = MagicMock(return_value=fake_resp)

    with (
        patch("extractors.rareanimes._get_scraper", return_value=fake_scraper),
        patch("extractors.domains.live_base", return_value="https://www.rareanimes.foo"),
    ):
        items = await rareanimes.get_recent(1)
    assert len(items) == 1
    assert items[0]["title"] == "Naruto Season 1 Hindi"
    assert items[0]["poster"] == "https://www.rareanimes.foo/poster.jpg"


@pytest.mark.anyio
async def test_toonworld4all_parses_props_encodes_for_requested_quality():
    from extractors.toonworld4all import toonworld4all

    post_html = """
    <div class="entry-content">
      <a href="https://archive.toonworld4all.me/episode/naruto-1x01">Watch Ep 01</a>
    </div>
    """
    props_ep = {
        "data": {
            "data": {
                "encodes": [
                    {
                        "resolution": "480p",
                        "readable": {"size": "110 MB"},
                        "files": [{"host": "Filepress", "link": "/redirect/r480"}],
                    },
                    {
                        "resolution": "1080p",
                        "readable": {"size": "450 MB"},
                        "files": [
                            {"host": "Filepress", "link": "/redirect/r1080_fp"},
                            {"host": "HubCloud", "link": "/redirect/r1080_hc"},
                        ],
                    },
                ]
            }
        }
    }
    arch_html = f"<script>window.__PROPS__ = {json.dumps(props_ep)};</script>"
    red_hc_html = f"<script>window.__PROPS__ = {json.dumps({'link': {'domain': 'https://hubcloud.one', 'hidden': 'video/abc123'}})};</script>"
    red_fp_html = f"<script>window.__PROPS__ = {json.dumps({'destination': 'https://filepress.store/file/xyz'})};</script>"

    def fake_get(url, **kwargs):
        if "naruto-s1" in url:
            return SimpleNamespace(status_code=200, text=post_html, url=url)
        if "archive.toonworld4all.me/episode/" in url:
            return SimpleNamespace(status_code=200, text=arch_html, url=url)
        if "r1080_hc" in url:
            return SimpleNamespace(status_code=200, text=red_hc_html, url=url)
        if "r1080_fp" in url:
            return SimpleNamespace(status_code=200, text=red_fp_html, url=url)
        return SimpleNamespace(status_code=404, text="", url=url)

    fake_scraper = MagicMock()
    fake_scraper.get = MagicMock(side_effect=fake_get)

    with (
        patch("extractors.toonworld4all._get_scraper", return_value=fake_scraper),
        patch.object(toonworld4all, "_sync_search", return_value=[{"title": "Naruto Season 1", "url": "https://toonworld4all.me/naruto-s1/", "poster": ""}]),
    ):
        res = await toonworld4all.resolve_episode("Naruto", season=1, episode=1, quality_pref="1080p")

    assert res is not None
    assert res["quality"] == "1080p"
    assert res["url"] == "https://hubcloud.one/drive/abc123"
    assert "https://filepress.store/file/xyz" in res["alternates"]


def test_shortener_rejects_locker_pages_and_reliability_prunes_sources():
    from extractors import reliability as rel
    from extractors.shortener import is_valid_media_destination

    assert not is_valid_media_destination("https://fpgo.xyz/file/abc")
    assert not is_valid_media_destination("https://mega.nz/file/abc#key")
    assert not is_valid_media_destination("https://drive.google.com/file/d/123/view")
    assert is_valid_media_destination("https://storage.googleapis.com/bucket/ep1.mkv")

    rel.reset()
    rel._source_bench["OldSource"] = 1.0  # already expired
    rel._source_failures["OldSource"] = [1.0]
    rel._prune(now=1000.0)
    assert "OldSource" not in rel._source_bench
    assert "OldSource" not in rel._source_failures


@pytest.mark.anyio
async def test_category_items_includes_movies_and_series():
    from api.client import api

    cat_html = """
    <html><body>
      <a href="https://animedekho.tv/series-hindi/naruto/">Naruto</a>
      <a href="https://animedekho.tv/movie-hindi/your-name/">Your Name</a>
    </body></html>
    """
    with patch("api.client.http_client.get", AsyncMock(return_value=cat_html)):
        res = await api.get_category_items("action", page=1)
    slugs = {it.slug for it in res.items}
    assert "naruto" in slugs
    assert "your-name" in slugs


def test_greenmotors_mediator_direct_decode_without_browser():
    import base64
    import codecs
    from extractors.browser_gate import decode_mediator_payload
    from extractors.fourkhdhub import fourkhdhub

    target_url = "https://hubcloud.mov/drive/test123"
    inner = json.dumps({
        "w": 10,
        "l": "https://greenmotors.cc/homelander/",
        "o": base64.b64encode(target_url.encode()).decode(),
    })
    b64_inner = base64.b64encode(inner.encode()).decode()
    rot = codecs.encode(b64_inner, "rot_13")
    b64_2 = base64.b64encode(rot.encode()).decode()
    payload = base64.b64encode(b64_2.encode()).decode()

    html_page = f"<script>s('o','{payload}',180*1000);</script>"
    assert decode_mediator_payload(html_page) == target_url

    fake_scraper = MagicMock()
    fake_scraper.get = MagicMock(return_value=SimpleNamespace(status_code=200, text=html_page))
    with (
        patch("extractors._base.get_shared_scraper", return_value=fake_scraper),
        patch("extractors.browser_gate.browser_available", return_value=False),
    ):
        assert fourkhdhub._unlock_mediator("https://greenmotors.club/?id=abc") == target_url


@pytest.mark.anyio
async def test_dns_dead_error_fails_fast_and_404_skips_domain_fallback():
    from utils.http import HTTPClient, _is_conn_dead_error
    from extractors import reliability as rel
    from api.client import api

    rel.reset()
    assert _is_conn_dead_error(
        ConnectionError("HTTPSConnectionPool(host='animedekho.app', port=443): Failed to resolve 'animedekho.app' (NameResolutionError)")
    )

    client = HTTPClient()
    fake_scraper = MagicMock()
    fake_scraper.get = MagicMock(side_effect=ConnectionError("Failed to resolve 'dead.example' (NameResolutionError)"))
    with patch.object(client, "_get_or_create_scraper", return_value=fake_scraper):
        with pytest.raises(ConnectionError):
            await client._cloudscraper_request("GET", "https://dead.example/epi/x/")
    assert fake_scraper.get.call_count == 1
    assert rel.is_host_benched("https://dead.example/epi/x/")

    calls = []

    async def fake_http_get(url, **kwargs):
        calls.append(url)
        raise Exception("404 Client Error: Not Found")

    with (
        patch("api.client.http_client.get", side_effect=fake_http_get),
        patch.object(api, "_candidate_bases", return_value=["https://animedekho.tv", "https://fallback.example"]),
    ):
        with pytest.raises(Exception, match="404"):
            await api._fetch_with_domain_fallback_meta("/epi/missing-1x1/")
    assert calls == ["https://animedekho.tv/epi/missing-1x1/"]


def test_cf_bypass_client_solves_clearance_and_turnstile_without_cloudscraper(monkeypatch):
    import pathlib
    import requests
    from utils.cf_bypass import (
        CFBypassSession,
        clear_cookie_cache,
        get_cf_bypass_url,
        solve_turnstile_sync,
    )

    # Confirm no production source module imports cloudscraper
    for folder in ("api", "bot", "extractors", "utils"):
        for py_file in pathlib.Path(folder).rglob("*.py"):
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            assert "import cloudscraper" not in content, f"Leftover cloudscraper import in {py_file}"

    clear_cookie_cache()
    from config import Config
    monkeypatch.setattr(Config, "CF_BYPASS_API_KEY", "cfb_test_key_123")
    monkeypatch.setattr(Config, "CF_BYPASS_URL", "https://cf-bypass.go.altare.global/")
    monkeypatch.setenv("CF_BYPASS_API_KEY", "cfb_test_key_123")
    monkeypatch.setenv("CF_BYPASS_URL", "https://cf-bypass.go.altare.global/")
    assert get_cf_bypass_url() == "https://cf-bypass.go.altare.global"

    # Mock clearance + retry flow inside CFBypassSession
    challenge_resp = SimpleNamespace(
        status_code=403,
        text="<html><title>Just a moment...</title><div class='cf-browser-verification'></div></html>",
        headers={"cf-mitigated": "challenge"},
    )
    ok_resp = SimpleNamespace(status_code=200, text="<html>OK</html>", headers={})

    post_calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        post_calls.append((url, json, headers))
        if url.endswith("/solve/clearance/pass"):
            return SimpleNamespace(
                status_code=200,
                content=b"{}",
                json=lambda: {
                    "ok": True,
                    "solved": True,
                    "cf_clearance": "cleared_tok_999",
                    "cookies": {"cf_clearance": "cleared_tok_999"},
                    "elapsed": 1.2,
                },
            )
        return SimpleNamespace(
            status_code=200,
            content=b"{}",
            json=lambda: {"ok": True, "solved": True, "token": "ts_tok_abc", "elapsed": 0.9},
        )

    sess = CFBypassSession()
    with (
        patch.object(requests.Session, "request", side_effect=[challenge_resp, ok_resp]) as mock_req,
        patch("utils.cf_bypass.requests.post", side_effect=fake_post),
    ):
        resp = sess.get("https://protected.example/anime")
        assert resp.status_code == 200
        assert mock_req.call_count == 2
        assert sess.cookies.get("cf_clearance") == "cleared_tok_999"

        ts_tok = solve_turnstile_sync("https://short.example/go", "0x4AAA")
        assert ts_tok == "ts_tok_abc"

    assert post_calls[0][0] == "https://cf-bypass.go.altare.global/solve/clearance/pass"
    assert post_calls[0][2]["X-Api-Key"] == "cfb_test_key_123"
    assert post_calls[1][0] == "https://cf-bypass.go.altare.global/solve/turnstile/pass"


@pytest.mark.anyio
async def test_get_episode_prefers_episode_path_and_never_hits_animedekho_app():
    from api.client import api

    ep_html = "<html><head><title>Overgeared Ep 1</title></head><body></body></html>"
    seen_urls = []

    async def fake_get(url, **kwargs):
        seen_urls.append(url)
        return ep_html

    with patch("api.client.http_client.get", side_effect=fake_get):
        ep = await api.get_episode("overgeared-1x1")

    assert seen_urls == ["https://animedekho.tv/episode/overgeared-1x1/"]
    assert all("animedekho.app" not in u for u in seen_urls)
    assert ep.page_url == "https://animedekho.tv/episode/overgeared-1x1/"


def test_is_confident_match_rejects_false_positives_and_keeps_valid_series():
    from utils.anime_match import is_confident_match

    # Cross-anime single-token collisions that previously slipped through
    assert not is_confident_match("Demon Slayer", "Goblin Slayer Season 1 Hindi", "https://x/goblin-slayer")
    assert not is_confident_match("Solo Leveling", "Leveling With The Gods", "https://x/leveling-gods")
    assert not is_confident_match("Dragon Ball Z", "Dragon Raja Hindi Dubbed", "https://x/dragon-raja")
    assert not is_confident_match(
        "That Time I Got Reincarnated as a Slime",
        "Reincarnated as a Sword Season 1",
        "https://x/reincarnated-sword",
    )
    assert not is_confident_match("Solo Leveling", "Top 100 Hindi Dubbed Anime Solo Leveling", "https://x/top-100")
    assert not is_confident_match("Naruto", "Boruto: Naruto Next Generations", "https://x/boruto")

    # Valid matches must continue to pass
    assert is_confident_match("Demon Slayer", "Demon Slayer Season 2 Hindi", "https://x/demon-slayer-s2")
    assert is_confident_match("Naruto", "Naruto Shippuden Hindi Dubbed", "https://x/naruto-shippuden")
    assert is_confident_match("Solo Leveling", "Solo Leveling Season 1", "https://x/solo-leveling-s1")


def test_rank_series_candidates_prefers_series_over_movie():
    from utils.anime_match import rank_series_candidates

    results = [
        {
            "title": "Demon Slayer: Kimetsu no Yaiba Infinity Castle I - The Movie (2025)",
            "url": "https://4khdhub.lol/demon-slayer-infinity-castle-movie-5110/",
        },
        {
            "title": "Demon Slayer: Kimetsu no Yaiba",
            "url": "https://4khdhub.lol/demon-slayer-kimetsu-no-yaiba-series-389/",
        },
    ]
    ranked = rank_series_candidates(results, "Demon Slayer: Kimetsu no Yaiba", season=1)
    assert len(ranked) == 1
    assert ranked[0]["url"].endswith("series-389/")

    # If a site only indexes the movie, series lookup must reject it rather than download the movie
    only_movie = [results[0]]
    assert rank_series_candidates(only_movie, "Demon Slayer: Kimetsu no Yaiba", season=1) == []
    # Explicit movie queries still work
    assert len(rank_series_candidates(only_movie, "Demon Slayer Infinity Castle Movie", season=1)) == 1


def test_parse_wordpress_articles_ignores_sidebar_widgets():
    from extractors._base import parse_wordpress_articles

    html = """
    <html><body>
      <main>
        <article>
          <h2><a href="https://site.test/series/solo-leveling/">Solo Leveling</a></h2>
        </article>
      </main>
      <aside id="secondary" class="widget-area">
        <article>
          <h2><a href="https://site.test/series/overgeared/">Overgeared</a></h2>
        </article>
      </aside>
    </body></html>
    """
    parsed = parse_wordpress_articles(html, source_name="TestSite")
    assert [p["title"] for p in parsed] == ["Solo Leveling"]


@pytest.mark.anyio
async def test_real_series_title_preserves_fallback_source_registry_title():
    from bot.handlers.callbacks import _real_series_title
    from extractors.multisource import multi_source_manager

    slug = "solo-leveling-deadtoons-test"
    multi_source_manager._slug_registry[slug] = {
        "source": "DeadToons",
        "title": "Solo Leveling",
        "url": "https://deadtoons.test/solo-leveling",
        "poster": "",
        "content_type": "series",
    }
    try:
        with patch("bot.handlers.callbacks.api.get_series", side_effect=AssertionError("should not query AnimeDekho")):
            resolved = await _real_series_title(slug, "wrong fallback")
        assert resolved == "Solo Leveling"
    finally:
        multi_source_manager._slug_registry.pop(slug, None)




