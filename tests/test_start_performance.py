"""Tests for /start welcome latency optimizations and config caching."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot.database import Database
from bot.handlers.commands import clear_start_pic_cache, cmd_start
from bot.ui import TelegramScreen, extract_photo_file_id, reply_screen


@pytest.mark.anyio
async def test_reply_screen_rewinds_photo_stream_on_rich_fallback():
    stream = BytesIO(b"fake-jpeg-bytes")

    async def fake_reply_rich(*args, **kwargs):
        kwargs["media"][0].media.media.read()  # Exhaust stream like upload does
        raise Exception("400 RICH_MESSAGE_UNSUPPORTED")

    async def fake_reply_photo(*, photo, caption, parse_mode, reply_markup=None):
        assert photo.read() == b"fake-jpeg-bytes"
        return "photo-sent"

    message = MagicMock()
    message.reply_rich = AsyncMock(side_effect=fake_reply_rich)
    message.reply_photo = AsyncMock(side_effect=fake_reply_photo)

    result = await reply_screen(message, TelegramScreen("Hi", "<h1>Hi</h1>"), photo=stream)
    assert result == "photo-sent"


def test_extract_photo_file_id_from_legacy_and_rich_message():
    legacy = SimpleNamespace(photo=SimpleNamespace(file_id="fid_legacy"))
    assert extract_photo_file_id(legacy) == "fid_legacy"

    rich = SimpleNamespace(
        photo=None,
        rich_message=SimpleNamespace(
            blocks=[SimpleNamespace(photo=SimpleNamespace(file_id="fid_rich"))]
        ),
    )
    assert extract_photo_file_id(rich) == "fid_rich"
    assert extract_photo_file_id(SimpleNamespace(photo=None, rich_message=None)) is None


@pytest.mark.anyio
async def test_database_config_cache_hits_and_invalidates_on_set():
    db = Database.__new__(Database)
    db._config_cache = {}
    db.config = MagicMock()
    db.config.find_one = AsyncMock(return_value={"_id": "start_msg", "value": "Hello"})
    db.config.update_one = AsyncMock()

    assert await db.get_config("start_msg") == "Hello"
    assert await db.get_config("start_msg") == "Hello"
    assert db.config.find_one.await_count == 1

    await db.set_config("start_msg", "Updated")
    assert await db.get_config("start_msg") == "Updated"
    assert db.config.find_one.await_count == 1


@pytest.mark.anyio
async def test_cmd_start_caches_file_id_and_does_not_block_on_log_or_track(tmp_path):
    clear_start_pic_cache()
    banner = tmp_path / "welcome.jpg"
    banner.write_bytes(b"img-bytes")

    track_started = asyncio.Event()
    track_gate = asyncio.Event()
    log_started = asyncio.Event()
    log_gate = asyncio.Event()

    async def slow_track(*args, **kwargs):
        track_started.set()
        await track_gate.wait()

    async def slow_log(*args, **kwargs):
        log_started.set()
        await log_gate.wait()

    fake_db = MagicMock()
    fake_db.is_banned = AsyncMock(return_value=False)
    fake_db.track_bot_user = MagicMock(side_effect=slow_track)
    fake_db.get_config = AsyncMock(return_value=None)
    fake_db.set_config = AsyncMock()
    fake_db.get_start_msg = AsyncMock(return_value=None)
    fake_db.get_start_pic = AsyncMock(return_value=None)

    fake_logger = MagicMock()
    fake_logger.log_bot_start = MagicMock(side_effect=slow_log)

    message = MagicMock()
    message.text = "/start"
    message.from_user = SimpleNamespace(id=123, username="tester", first_name="Test")
    message.reply_text = AsyncMock()

    sent_photos = []

    async def fake_reply_screen(msg, screen, *, reply_markup=None, photo=None):
        sent_photos.append(photo)
        return SimpleNamespace(photo=SimpleNamespace(file_id="AgAC_cached_123"))

    with (
        patch("bot.database.db", fake_db),
        patch("bot.logger.bot_logger", fake_logger),
        patch("bot.handlers.commands._default_start_pic", return_value=str(banner)),
        patch("bot.handlers.commands.reply_screen", side_effect=fake_reply_screen),
    ):
        # First /start uploads the local file and completes without waiting on track/log.
        await asyncio.wait_for(cmd_start(MagicMock(), message), timeout=1.0)
        assert hasattr(sent_photos[0], "read")

        # Let background tasks finish so cached_start_pic persistence is exercised cleanly.
        track_gate.set()
        log_gate.set()
        await asyncio.sleep(0.05)
        assert track_started.is_set()
        assert log_started.is_set()

        # Second /start reuses the cached file_id directly (no file open/upload).
        await asyncio.wait_for(cmd_start(MagicMock(), message), timeout=1.0)
        assert sent_photos[1] == "AgAC_cached_123"
