"""Rich-message presentation and compatibility tests."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.telegram.types import CallbackQuery
from bot.ui import (
    TelegramScreen,
    edit_screen,
    multi_quality_screen,
    reply_screen,
    search_screen,
    send_screen,
    series_detail_screen,
    welcome_screen,
)


class _Series:
    title = "Sato-san & Me"
    source = "AnimeDekho"
    genres = ["Romance", "Comedy"]
    description = "A quiet <school> life & a surprising smile."
    seasons = {1: object()}
    season_count = 1
    total_episodes = 12


def test_welcome_uses_native_rich_blocks_and_keeps_legacy_html():
    screen = welcome_screen("<a href='tg://user?id=42'>A & B</a>")

    assert "<h1>A N I M E D E K H O</h1>" in screen.rich_text
    assert "<details><summary>How it works</summary>" in screen.rich_text
    assert "<ul>" in screen.rich_text
    assert "<h1>" not in screen.text
    assert screen.text.startswith("<b>A N I M E D E K H O</b>")


def test_dynamic_screen_content_is_html_escaped():
    screen = series_detail_screen(_Series(), "Source <unsafe>")

    assert "Sato-san &amp; Me" in screen.rich_text
    assert "Source &lt;unsafe&gt;" in screen.rich_text
    assert "A quiet &lt;school&gt; life &amp; a surprising smile." in screen.rich_text
    assert "<details><summary>Synopsis</summary>" in screen.rich_text

    search = search_screen("A & B <test>", 3)
    assert "A &amp; B &lt;test&gt;" in search.rich_text
    assert "3 title(s) found" in search.rich_text


def test_multi_quality_screen_marks_native_checkboxes():
    labels = {
        "4": ("480p", "480p (SD)"),
        "7": ("720p", "720p (HD)"),
        "1": ("1080p", "1080p (FHD)"),
        "k": ("4K", "4K (UHD)"),
    }

    screen = multi_quality_screen("7k", labels)

    assert '<input type="checkbox" checked>720p (HD)' in screen.rich_text
    assert '<input type="checkbox" checked>4K (UHD)' in screen.rich_text
    assert '<input type="checkbox">480p (SD)' in screen.rich_text
    assert "720p · 4K" in screen.text


@pytest.mark.anyio
async def test_reply_screen_embeds_cover_in_native_rich_message():
    message = MagicMock()
    message.reply_rich = AsyncMock(return_value="sent")
    screen = welcome_screen("Friend")

    result = await reply_screen(message, screen, photo="https://example.com/cover.jpg")

    assert result == "sent"
    message.reply_rich.assert_awaited_once()
    args, kwargs = message.reply_rich.await_args
    assert args[0].startswith('<img src="tg://photo?id=cover"/>')
    assert kwargs["media"][0].id == "cover"
    assert kwargs["media"][0].media.media == "https://example.com/cover.jpg"


@pytest.mark.anyio
async def test_reply_screen_falls_back_when_telegram_rejects_rich_messages():
    message = MagicMock()
    message.reply_rich = AsyncMock(side_effect=Exception("400 RICH_MESSAGE_UNSUPPORTED"))
    message.reply_text = AsyncMock(return_value="legacy")
    screen = welcome_screen("Friend")

    result = await reply_screen(message, screen)

    assert result == "legacy"
    message.reply_text.assert_awaited_once()
    assert message.reply_text.await_args.args[0] == screen.text


@pytest.mark.anyio
async def test_send_screen_does_not_hide_transport_errors():
    client = MagicMock()
    client.send_rich_message = AsyncMock(side_effect=RuntimeError("connection lost"))

    with pytest.raises(RuntimeError, match="connection lost"):
        await send_screen(client, 42, welcome_screen("Friend"))

    client.send_message.assert_not_called()


@pytest.mark.anyio
async def test_edit_screen_passes_rich_text_to_message_edit():
    message = MagicMock()
    message.edit_text = AsyncMock(return_value="edited")
    screen = TelegramScreen("Legacy", "<h1>Native</h1>")

    assert await edit_screen(message, screen) == "edited"
    kwargs = message.edit_text.await_args.kwargs
    assert kwargs["rich_text"] == "<h1>Native</h1>"
    assert message.edit_text.await_args.args[0] == "Legacy"


@pytest.mark.anyio
async def test_edit_screen_supports_callbackquery_shortcut():
    query = MagicMock(spec=CallbackQuery)
    query.edit_message_text = AsyncMock(return_value="edited")
    screen = TelegramScreen("Legacy", "<h1>Native</h1>")

    assert await edit_screen(query, screen) == "edited"
    assert query.edit_message_text.await_args.kwargs["rich_text"] == "<h1>Native</h1>"
