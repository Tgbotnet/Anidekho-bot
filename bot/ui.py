"""Native Telegram rich-message UI with a safe HTML compatibility mode.

WZGram 3.1.7 can send Telegram's structured rich messages.  The rest of the
bot still receives a normal HTML screen, so older frameworks, Telegram
clients and accounts without rich-message support keep the same navigation.
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import logging
from typing import Any

from bot.telegram import enums
from bot.telegram.types import CallbackQuery

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TelegramScreen:
    """One UI screen in native rich-message and legacy HTML forms."""

    text: str
    rich_text: str | None = None


def as_screen(value: TelegramScreen | str) -> TelegramScreen:
    return value if isinstance(value, TelegramScreen) else TelegramScreen(value)


def _is_rich_compatibility_error(error: Exception) -> bool:
    """Only retry errors that indicate unavailable rich-message support."""
    if isinstance(error, (AttributeError, TypeError)):
        return True
    message = str(error).upper()
    return any(marker in message for marker in (
        "RICH_MESSAGE_UNSUPPORTED",
        "RICH_MESSAGE_NOT_SUPPORTED",
        "PREMIUM_ACCOUNT_REQUIRED",
        "RICH_TEXT_INVALID",
        "RICH_MESSAGE_HTML_INVALID",
    ))


def _rich_photo(photo: Any) -> list[Any] | None:
    if photo is None:
        return None
    # Imported lazily so importing UI formatters still works with Pyrogram.
    from bot.telegram import types

    return [types.InputRichMessageMedia(
        id="cover",
        media=types.InputMediaPhoto(photo),
    )]


def _with_cover(screen: TelegramScreen) -> str:
    return f'<img src="tg://photo?id=cover"/>\n{screen.rich_text}'


async def reply_screen(
    message: Any,
    screen: TelegramScreen | str,
    *,
    reply_markup: Any = None,
    photo: Any = None,
) -> Any:
    """Reply with a rich screen, optionally embedding a cover image."""
    screen = as_screen(screen)
    if screen.rich_text:
        try:
            rich_text = _with_cover(screen) if photo is not None else screen.rich_text
            return await message.reply_rich(
                rich_text,
                parse_mode=enums.ParseMode.HTML,
                media=_rich_photo(photo),
                disable_web_page_preview=True,
                reply_markup=reply_markup,
            )
        except Exception as error:
            if not _is_rich_compatibility_error(error):
                raise
            log.debug("Rich reply unavailable; using HTML fallback: %s", error)

    if photo is not None:
        return await message.reply_photo(
            photo=photo,
            caption=screen.text[:1024],
            parse_mode=enums.ParseMode.HTML,
            reply_markup=reply_markup,
        )
    return await message.reply_text(
        screen.text,
        parse_mode=enums.ParseMode.HTML,
        reply_markup=reply_markup,
    )


async def send_screen(
    client: Any,
    chat_id: int | str,
    screen: TelegramScreen | str,
    *,
    reply_markup: Any = None,
    photo: Any = None,
) -> Any:
    """Send a rich screen to a chat without requiring a Message shortcut."""
    screen = as_screen(screen)
    if screen.rich_text:
        try:
            rich_text = _with_cover(screen) if photo is not None else screen.rich_text
            return await client.send_rich_message(
                chat_id=chat_id,
                rich_text=rich_text,
                parse_mode=enums.ParseMode.HTML,
                media=_rich_photo(photo),
                disable_web_page_preview=True,
                reply_markup=reply_markup,
            )
        except Exception as error:
            if not _is_rich_compatibility_error(error):
                raise
            log.debug("Rich send unavailable; using HTML fallback: %s", error)

    if photo is not None:
        return await client.send_photo(
            chat_id=chat_id,
            photo=photo,
            caption=screen.text[:1024],
            parse_mode=enums.ParseMode.HTML,
            reply_markup=reply_markup,
        )
    return await client.send_message(
        chat_id=chat_id,
        text=screen.text,
        parse_mode=enums.ParseMode.HTML,
        disable_web_page_preview=True,
        reply_markup=reply_markup,
    )


async def edit_screen(
    target: Any,
    screen: TelegramScreen | str,
    *,
    reply_markup: Any = None,
) -> Any:
    """Edit either a Message or CallbackQuery into a native rich screen."""
    screen = as_screen(screen)
    if isinstance(target, CallbackQuery):
        editor = target.edit_message_text
    else:
        editor = target.edit_text

    rich_kwargs = {}
    if screen.rich_text:
        rich_kwargs = {
            "rich_text": screen.rich_text,
            "rich_text_parse_mode": enums.ParseMode.HTML,
        }
    try:
        return await editor(
            screen.text,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=reply_markup,
            **rich_kwargs,
        )
    except Exception as error:
        if not screen.rich_text or not _is_rich_compatibility_error(error):
            raise
        log.debug("Rich edit unavailable; using HTML fallback: %s", error)

    return await editor(
        screen.text,
        parse_mode=enums.ParseMode.HTML,
        reply_markup=reply_markup,
    )


def welcome_screen(user_mention: str) -> TelegramScreen:
    fallback = (
        f"🍿 <b>AnimeDekho</b> — {user_mention}\n\n"
        "<blockquote><b>Your anime, on demand.</b>\n"
        "Search any title, pick a quality and I'll deliver it — 480p → 4K, "
        "Hindi-dubbed series &amp; movies, one tidy post per show.</blockquote>"
    )
    rich = (
        "<h1>🍿 AnimeDekho</h1>"
        f"<p>Welcome, {user_mention}.</p>"
        "<blockquote><b>Your anime, on demand.</b></blockquote>"
        "<h2>Start watching</h2>"
        "<ul>"
        "<li>🔎 <b>Find</b> any anime series or movie</li>"
        "<li>🎞 <b>Choose</b> 480p, 720p, 1080p or 4K</li>"
        "<li>📥 <b>Download</b> Hindi-dubbed releases in one tap</li>"
        "</ul>"
        "<details><summary>How it works</summary>"
        "<ol><li>Search for a title or browse a source.</li>"
        "<li>Select a season and episode.</li>"
        "<li>Pick one or more video qualities.</li></ol>"
        "</details>"
        "<footer>Use the buttons below to explore.</footer>"
    )
    return TelegramScreen(fallback, rich)


def about_screen() -> TelegramScreen:
    fallback = (
        "🍿 <b>ABOUT ANIMEDEKHO</b> 🍿\n\n"
        "<blockquote><b>🤖 Bot:</b> AnimeDekho\n"
        "<b>⚡ Engine:</b> V3 streaming · multi-audio HLS / DASH\n"
        "<b>🐍 Framework:</b> WZGram rich messages\n\n"
        "<b>🎬 Watch</b>\n"
        "• Netflix-style auto thumbnail on every upload\n"
        "• 480p → 720p → 1080p → 4K, Hindi dub first\n"
        "• One master post per anime, updated in place\n\n"
        "<b>⚙️ Automate</b>\n"
        "• Auto episode monitor &amp; airing schedules\n"
        "• Channel auto-mapping &amp; dedicated channels\n"
        "• Anti-copyright 2-minute invite links &amp; auto-delete\n"
        "• Optional DOWNLOAD gate behind a second channel</blockquote>\n\n"
        "<i>Tap below to go back to the menu.</i>"
    )
    rich = (
        "<h1>🍿 About AnimeDekho</h1>"
        "<p>Automated anime discovery and delivery for Telegram.</p>"
        "<h2>🎬 Watch</h2>"
        "<ul><li>Branded thumbnail on every upload</li>"
        "<li>480p, 720p, 1080p and 4K quality choices</li>"
        "<li>Hindi-dubbed audio and multi-audio downloads</li>"
        "<li>One up-to-date master post per anime</li></ul>"
        "<h2>⚙️ Automation</h2>"
        "<ul><li>Episode monitor and airing schedules</li>"
        "<li>Multi-source failover and dedicated channels</li>"
        "<li>Secure expiring invite links and download gates</li></ul>"
        "<footer>Powered by WZGram rich messages · V3 streaming</footer>"
    )
    return TelegramScreen(fallback, rich)


def help_screen(owner_help: str = "", *, owner: bool = False) -> TelegramScreen:
    fallback = (
        "📖 <b>AnimeDekho — Help</b>\n\n"
        "<b>🧭 Everyday</b>\n"
        "• /start — Main menu\n"
        "• /search &lt;name&gt; — Search anime or movies\n"
        "• /browser_source — Browse recently released anime across sources\n"
        "• /schedule — Today's airing schedule\n"
        "• /commands — Interactive categorized guide\n"
        "• /help — This message\n\n"
        "💡 <i>Just type any anime name in chat to search!</i>"
        f"{owner_help}"
    )
    owner_rich = ""
    if owner:
        owner_rich = (
            "<details><summary>🎛️ Owner and admin commands</summary>"
            "<ul><li><code>/settings</code> — Live bot controls</li>"
            "<li><code>/source</code> — Default download source</li>"
            "<li><code>/automonitor</code> — Automatic releases</li>"
            "<li><code>/broadcast</code> — User announcements</li>"
            "<li><code>/addbot</code> — Child worker bots</li>"
            "<li><code>/commands</code> — Complete command catalog</li></ul>"
            "</details>"
        )
    rich = (
        "<h1>📖 AnimeDekho Help</h1>"
        "<h2>🧭 Everyday commands</h2>"
        "<ul><li><code>/start</code> — Main menu</li>"
        "<li><code>/search &lt;name&gt;</code> — Find anime and movies</li>"
        "<li><code>/browser_source</code> — Browse recent releases</li>"
        "<li><code>/schedule</code> — Today's airing schedule</li>"
        "<li><code>/commands</code> — Interactive command guide</li>"
        "<li><code>/help</code> — This guide</li></ul>"
        "<blockquote>💡 Tip: type any anime name directly in chat to search.</blockquote>"
        f"{owner_rich}"
        "<footer>Choose a title, season, episode, then your preferred quality.</footer>"
    )
    return TelegramScreen(fallback, rich)


def main_menu_screen() -> TelegramScreen:
    return TelegramScreen(
        "🎌 <b>AnimeDekho Bot</b>\n\nChoose an option:",
        "<h1>🎌 AnimeDekho</h1><p>What would you like to watch?</p>"
        "<footer>Browse new releases, sources or genres below.</footer>",
    )


def listing_screen(
    title: str,
    *,
    icon: str,
    page: int | None = None,
    max_page: int | None = None,
) -> TelegramScreen:
    safe_title = html.escape(title)
    page_text = ""
    rich_page = ""
    if page is not None:
        page_text = f" — Page {page}" + (f"/{max_page}" if max_page else "")
        rich_page = f"<p><b>Page {page}</b>" + (f" of {max_page}" if max_page else "") + "</p>"
    return TelegramScreen(
        f"{icon} <b>{safe_title}</b>{page_text}",
        f"<h1>{icon} {safe_title}</h1>{rich_page}<footer>Choose a title below.</footer>",
    )


def search_screen(query: str, result_count: int, diagnostics: str = "") -> TelegramScreen:
    safe_query = html.escape(query)
    fallback = (
        f"{diagnostics}🔍 <b>Results for:</b> {safe_query}\n\n"
        "🎯 <i>Tap a title to open it:</i>"
    )
    rich = (
        "<h1>🔍 Search results</h1>"
        f"<p>Results for <b>{safe_query}</b></p>"
        f"<footer>{result_count} title(s) found · Tap a result below to open it.</footer>"
    )
    if diagnostics:
        rich = f"<details><summary>Admin diagnostics</summary><p>{diagnostics}</p></details>{rich}"
    return TelegramScreen(fallback, rich)


def sources_menu_text() -> str:
    return "🌐 <b>Browse Recent Anime Releases by Source</b>\n"


def sources_screen(sources: list[tuple[str, str, str]]) -> TelegramScreen:
    lines = [
        "🌐 <b>Browse Recent Anime Releases by Source</b>\n",
        "Select a source below to browse its newest anime episodes &amp; releases:\n",
    ]
    rich_items = []
    for name, desc, emoji in sources:
        lines.append(f"• {emoji} <b>{html.escape(name)}</b> — {html.escape(desc)}")
        rich_items.append(
            f"<li>{emoji} <b>{html.escape(name)}</b> — {html.escape(desc)}</li>"
        )
    lines.append(
        "\n<i>💡 Tip: You can also type <code>/browser_source &lt;source&gt;</code> to jump straight in!</i>"
    )
    rich = (
        "<h1>🌐 Browse by source</h1>"
        "<p>Explore the newest episodes and releases from your favourite providers.</p>"
        f"<details open><summary>Available sources · {len(sources)}</summary>"
        f"<ul>{''.join(rich_items)}</ul></details>"
        "<footer>Tip: /browser_source &lt;source&gt; opens a provider directly.</footer>"
    )
    return TelegramScreen("\n".join(lines), rich)


def source_page_screen(source_name: str, page: int) -> TelegramScreen:
    safe_source = html.escape(source_name)
    return TelegramScreen(
        f"🌐 <b>{safe_source}</b> — Recently Released Anime\n"
        f"<i>Page {page} • Tap an anime below to view episodes &amp; download:</i>",
        f"<h1>🌐 {safe_source}</h1><h2>Recently released anime</h2>"
        f"<p><b>Page {page}</b></p><footer>Tap a title for episodes and downloads.</footer>",
    )


def series_detail_screen(series: Any, source: str) -> TelegramScreen:
    title = html.escape(series.title)
    source = html.escape(source)
    genres = html.escape(", ".join(series.genres[:6])) if series.genres else ""
    description = html.escape(str(series.description or "").strip())
    if len(description) > 350:
        description = description[:347].rstrip() + "…"

    text = f"📺 <b>{title}</b>\n🔗 <i>Source: {source}</i>\n\n"
    if genres:
        text += f"🏷 {genres}\n"
    if description:
        text += f"\n{description}\n"

    if not series.seasons:
        text += "\n⚠️ No episodes found on this page."
        rich_tail = "<blockquote>⚠️ No episodes were found on this page.</blockquote>"
    else:
        text += (
            f"\n📂 <b>{series.season_count} Season(s)</b> · {series.total_episodes} episodes\n"
            "Select a season:"
        )
        rich_tail = (
            f"<h2>Choose a season</h2><p><b>{series.season_count}</b> season(s) · "
            f"<b>{series.total_episodes}</b> episodes</p><footer>Select a season below.</footer>"
        )

    rich = f"<h1>📺 {title}</h1><p><b>Source:</b> {source}</p>"
    if genres:
        rich += f"<p>🏷 {genres}</p>"
    if description:
        rich += f"<details><summary>About this series</summary><p>{description}</p></details>"
    rich += rich_tail
    return TelegramScreen(text, rich)


def movie_detail_screen(movie: Any) -> TelegramScreen:
    title = html.escape(movie.title)
    genres = html.escape(", ".join(movie.genres[:6])) if movie.genres else ""
    description = html.escape(str(movie.description or "").strip())
    if len(description) > 350:
        description = description[:347].rstrip() + "…"
    text = f"🎬 <b>{title}</b>\n\n"
    rich = f"<h1>🎬 {title}</h1>"
    if genres:
        text += f"🏷 {genres}\n"
        rich += f"<p>🏷 {genres}</p>"
    if description:
        text += f"\n{description}\n"
        rich += f"<details><summary>About this movie</summary><p>{description}</p></details>"
    text += "\n📊 <b>Select quality to download:</b>"
    rich += "<h2>Select quality</h2><footer>Choose one, all, or multiple qualities below.</footer>"
    return TelegramScreen(text, rich)


def season_screen(title: str, season: int, episode_count: int) -> TelegramScreen:
    title = html.escape(title)
    fallback = (
        f"📺 <b>{title}</b>\n"
        f"📂 Season {season} — {episode_count} episode(s)\n\nSelect an episode:"
    )
    rich = (
        f"<h1>📺 {title}</h1><h2>Season {season}</h2>"
        f"<p><b>{episode_count}</b> episode(s) available</p>"
        "<footer>Select an episode or download the whole season.</footer>"
    )
    return TelegramScreen(fallback, rich)


def episode_screen(title: str) -> TelegramScreen:
    title = html.escape(title)
    return TelegramScreen(
        f"▶️ <b>{title}</b>\n\n📊 <b>Select quality to download:</b>",
        f"<h1>▶️ {title}</h1><h2>Select quality</h2>"
        "<footer>Choose one, all, or multiple qualities below.</footer>",
    )


def multi_quality_screen(mask: str, labels: dict[str, tuple[str, str]]) -> TelegramScreen:
    selected = [labels[code][0] for code in "471k" if code in mask]
    summary = ", ".join(selected) if selected else "None"
    fallback = (
        "✨ <b>Multi-Quality Download</b>\n\n"
        f"<b>Selected:</b> {summary}\n"
        "Tap a quality to toggle it, then start the download:"
    )
    items = []
    for code in "471k":
        if code not in labels:
            continue
        checked = " checked" if code in mask else ""
        items.append(
            f'<li><input type="checkbox"{checked}>{html.escape(labels[code][1])}</li>'
        )
    rich = (
        "<h1>✨ Multi-Quality Download</h1>"
        f"<p><b>Selected:</b> {html.escape(summary)}</p>"
        f"<ul>{''.join(items)}</ul>"
        "<footer>Toggle qualities below, then tap Download Selected.</footer>"
    )
    return TelegramScreen(fallback, rich)
