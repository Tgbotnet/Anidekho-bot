"""Native Telegram rich-message UI with a safe HTML compatibility mode.

Netflix / Crunchyroll dark-cinematic design language:
  — Clean typography with thin dividers and monospaced accents
  — Minimal emoji, used only as semantic markers
  — Blockquote panels for content summaries
  — Spacious vertical rhythm, never cluttered
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import logging
from typing import Any
import weakref

from bot.telegram import Client, enums
from bot.telegram.types import CallbackQuery
from bot.emojis import LINE, LINE_SHORT, BAR_FILL, BAR_EMPTY, BULLET, DOT

log = logging.getLogger(__name__)

_RICH_UNSUPPORTED_CLIENTS: weakref.WeakSet[Any] = weakref.WeakSet()
_GLOBAL_RICH_UNSUPPORTED_MARKERS = (
    "RICH_MESSAGE_UNSUPPORTED",
    "RICH_MESSAGE_NOT_SUPPORTED",
    "PREMIUM_ACCOUNT_REQUIRED",
)


# ═══════════════════════════════════════════════════════════════════════
#  TelegramScreen — dual rich / HTML fallback container
# ═══════════════════════════════════════════════════════════════════════

@dataclass(frozen=True, slots=True)
class TelegramScreen:
    """One UI screen in native rich-message and legacy HTML forms."""

    text: str
    rich_text: str | None = None


def as_screen(value: TelegramScreen | str) -> TelegramScreen:
    return value if isinstance(value, TelegramScreen) else TelegramScreen(value)


def _is_rich_compatibility_error(error: Exception) -> bool:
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


def _is_global_rich_unsupported(error: Exception) -> bool:
    message = str(error).upper()
    return any(marker in message for marker in _GLOBAL_RICH_UNSUPPORTED_MARKERS)


def _client_supports_rich(client: Any) -> bool:
    if isinstance(client, Client) and client in _RICH_UNSUPPORTED_CLIENTS:
        return False
    return True


def _mark_rich_unsupported(client: Any, error: Exception) -> None:
    if isinstance(client, Client) and _is_global_rich_unsupported(error):
        _RICH_UNSUPPORTED_CLIENTS.add(client)


def _rewind_photo(photo: Any) -> None:
    seek = getattr(photo, "seek", None)
    if callable(seek):
        try:
            seek(0)
        except Exception:
            pass


def extract_photo_file_id(sent_message: Any) -> str | None:
    """Return the Telegram photo ``file_id`` from a sent message (legacy or rich)."""
    if sent_message is None:
        return None
    photo = getattr(sent_message, "photo", None)
    fid = getattr(photo, "file_id", None) if photo is not None else None
    if isinstance(fid, str) and fid:
        return fid
    rich = getattr(sent_message, "rich_message", None)
    blocks = getattr(rich, "blocks", None) if rich is not None else None
    if isinstance(blocks, (list, tuple)):
        for block in blocks:
            b_photo = getattr(block, "photo", None)
            b_fid = getattr(b_photo, "file_id", None) if b_photo is not None else None
            if isinstance(b_fid, str) and b_fid:
                return b_fid
    return None


def _rich_photo(photo: Any) -> list[Any] | None:
    if photo is None:
        return None
    from bot.telegram import types
    return [types.InputRichMessageMedia(
        id="cover",
        media=types.InputMediaPhoto(photo),
    )]


def _with_cover(screen: TelegramScreen) -> str:
    return f'<img src="tg://photo?id=cover"/>\n{screen.rich_text}'


# ═══════════════════════════════════════════════════════════════════════
#  Screen I/O — reply, send, edit with rich fallback
# ═══════════════════════════════════════════════════════════════════════

async def reply_screen(
    message: Any,
    screen: TelegramScreen | str,
    *,
    reply_markup: Any = None,
    photo: Any = None,
) -> Any:
    screen = as_screen(screen)
    client = getattr(message, "_client", None)
    if screen.rich_text and _client_supports_rich(client):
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
            _mark_rich_unsupported(client, error)
            _rewind_photo(photo)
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
    screen = as_screen(screen)
    if screen.rich_text and _client_supports_rich(client):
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
            _mark_rich_unsupported(client, error)
            _rewind_photo(photo)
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
    screen = as_screen(screen)
    if isinstance(target, CallbackQuery):
        editor = target.edit_message_text
    else:
        editor = target.edit_text

    client = getattr(target, "_client", None)
    rich_kwargs = {}
    if screen.rich_text and _client_supports_rich(client):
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
        if not rich_kwargs or not _is_rich_compatibility_error(error):
            raise
        _mark_rich_unsupported(client, error)
        log.debug("Rich edit unavailable; using HTML fallback: %s", error)

    return await editor(
        screen.text,
        parse_mode=enums.ParseMode.HTML,
        reply_markup=reply_markup,
    )


# ═══════════════════════════════════════════════════════════════════════
#  Welcome / Start
# ═══════════════════════════════════════════════════════════════════════

def welcome_screen(user_mention: str) -> TelegramScreen:
    fallback = (
        f"<b>A N I M E D E K H O</b>\n"
        f"{LINE}\n\n"
        f"Hey {user_mention} — welcome.\n\n"
        f"<blockquote>"
        f"Your personal anime streaming bot.\n"
        f"Hindi-dubbed series &amp; movies — 480p to 4K —\n"
        f"search, pick a quality, and it's delivered.</blockquote>\n\n"
        f"<b>Getting started</b>\n"
        f"{BULLET} Type any anime name to search\n"
        f"{BULLET} Browse sources or genres below\n"
        f"{BULLET} Tap an episode, choose quality, done\n\n"
        f"<i>{LINE_SHORT}</i>"
    )
    rich = (
        "<h1>A N I M E D E K H O</h1>"
        f"<p>Hey {user_mention} — welcome.</p>"
        "<blockquote><b>Your personal anime streaming bot.</b>\n"
        "Hindi-dubbed series &amp; movies, 480p to 4K.\n"
        "Search, pick a quality, done.</blockquote>"
        "<h2>Getting started</h2>"
        "<ul>"
        "<li>Type any anime name to search</li>"
        "<li>Browse sources or genres below</li>"
        "<li>Tap an episode, choose quality, done</li>"
        "</ul>"
        "<details><summary>How it works</summary>"
        "<ol><li>Search for a title or browse a source</li>"
        "<li>Select a season and episode</li>"
        "<li>Pick one or more video qualities</li></ol>"
        "</details>"
    )
    return TelegramScreen(fallback, rich)


# ═══════════════════════════════════════════════════════════════════════
#  About
# ═══════════════════════════════════════════════════════════════════════

def about_screen() -> TelegramScreen:
    fallback = (
        f"<b>A B O U T</b>\n"
        f"{LINE}\n\n"
        f"<blockquote>"
        f"<b>Engine</b> {DOT} V3 Streaming {DOT} HLS / DASH\n"
        f"<b>Framework</b> {DOT} WZGram {DOT} Rich Messages\n"
        f"<b>Quality</b> {DOT} 480p {DOT} 720p {DOT} 1080p {DOT} 4K</blockquote>\n\n"
        f"<b>▸ STREAMING</b>\n"
        f"{BULLET} Cinematic auto-thumbnails on every upload\n"
        f"{BULLET} Hindi dub first, multi-audio support\n"
        f"{BULLET} One master post per series, updated live\n\n"
        f"<b>▸ AUTOMATION</b>\n"
        f"{BULLET} Episode monitor &amp; airing schedules\n"
        f"{BULLET} Channel auto-mapping &amp; dedicated channels\n"
        f"{BULLET} Secure 2-min expiring invite links\n"
        f"{BULLET} Optional DOWNLOAD gate\n\n"
        f"<i>{LINE_SHORT}</i>"
    )
    rich = (
        "<h1>About AnimeDekho</h1>"
        "<p>Automated anime discovery and delivery for Telegram.</p>"
        "<h2>▸ Streaming</h2>"
        "<ul><li>Cinematic auto-thumbnails on every upload</li>"
        "<li>480p, 720p, 1080p and 4K quality</li>"
        "<li>Hindi-dubbed audio, multi-audio downloads</li>"
        "<li>One master post per series, always up to date</li></ul>"
        "<h2>▸ Automation</h2>"
        "<ul><li>Episode monitor and airing schedules</li>"
        "<li>Multi-source failover and dedicated channels</li>"
        "<li>Secure expiring invite links and download gates</li></ul>"
        "<footer>V3 Streaming · WZGram Rich Messages</footer>"
    )
    return TelegramScreen(fallback, rich)


# ═══════════════════════════════════════════════════════════════════════
#  Help
# ═══════════════════════════════════════════════════════════════════════

def help_screen(owner_help: str = "", *, owner: bool = False) -> TelegramScreen:
    fallback = (
        f"<b>H E L P</b>\n"
        f"{LINE}\n\n"
        f"<b>▸ EVERYDAY</b>\n"
        f"{BULLET} /start — Main menu\n"
        f"{BULLET} /search &lt;name&gt; — Find anime or movies\n"
        f"{BULLET} /browser_source — Browse recent releases\n"
        f"{BULLET} /schedule — Today's airing schedule\n"
        f"{BULLET} /commands — Interactive command guide\n"
        f"{BULLET} /help — This message\n\n"
        f"<i>💡 Tip: type any anime name directly to search.</i>"
        f"{owner_help}"
    )
    owner_rich = ""
    if owner:
        owner_rich = (
            "<details><summary>▸ Owner &amp; Admin</summary>"
            "<ul><li><code>/settings</code> — Live bot controls</li>"
            "<li><code>/source</code> — Default download source</li>"
            "<li><code>/automonitor</code> — Automatic releases</li>"
            "<li><code>/broadcast</code> — User announcements</li>"
            "<li><code>/addbot</code> — Child worker bots</li>"
            "<li><code>/commands</code> — Complete command catalog</li></ul>"
            "</details>"
        )
    rich = (
        "<h1>Help</h1>"
        "<h2>▸ Everyday</h2>"
        "<ul><li><code>/start</code> — Main menu</li>"
        "<li><code>/search &lt;name&gt;</code> — Find anime and movies</li>"
        "<li><code>/browser_source</code> — Browse recent releases</li>"
        "<li><code>/schedule</code> — Today's airing schedule</li>"
        "<li><code>/commands</code> — Interactive command guide</li>"
        "<li><code>/help</code> — This guide</li></ul>"
        "<blockquote>💡 Type any anime name directly in chat to search.</blockquote>"
        f"{owner_rich}"
        "<footer>Search › Season › Episode › Quality › Download</footer>"
    )
    return TelegramScreen(fallback, rich)


# ═══════════════════════════════════════════════════════════════════════
#  Main Menu
# ═══════════════════════════════════════════════════════════════════════

def main_menu_screen() -> TelegramScreen:
    return TelegramScreen(
        (
            f"<b>A N I M E D E K H O</b>\n"
            f"{LINE}\n\n"
            "What would you like to watch?"
        ),
        (
            "<h1>A N I M E D E K H O</h1>"
            "<p>What would you like to watch?</p>"
            "<footer>Browse new releases, sources, or genres below.</footer>"
        ),
    )


# ═══════════════════════════════════════════════════════════════════════
#  Search
# ═══════════════════════════════════════════════════════════════════════

def search_screen(query: str, result_count: int, diagnostics: str = "") -> TelegramScreen:
    safe_query = html.escape(query)
    fallback = (
        f"{diagnostics}"
        f"🔍  <b>RESULTS</b>  {DOT}  <code>{safe_query}</code>\n"
        f"{LINE}\n\n"
        f"<i>{result_count} title(s) found — tap to open:</i>"
    )
    rich = (
        "<h1>🔍 Search Results</h1>"
        f"<p>Results for <b>{safe_query}</b></p>"
        f"<footer>{result_count} title(s) found {DOT} Tap a result to open it.</footer>"
    )
    if diagnostics:
        rich = f"<details><summary>Admin diagnostics</summary><p>{diagnostics}</p></details>{rich}"
    return TelegramScreen(fallback, rich)


# ═══════════════════════════════════════════════════════════════════════
#  Listings & Pagination
# ═══════════════════════════════════════════════════════════════════════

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
        page_text = f"  {DOT}  Page {page}" + (f"/{max_page}" if max_page else "")
        rich_page = f"<p><b>Page {page}</b>" + (f" of {max_page}" if max_page else "") + "</p>"
    return TelegramScreen(
        f"{icon}  <b>{safe_title}</b>{page_text}\n{LINE}",
        f"<h1>{icon} {safe_title}</h1>{rich_page}<footer>Select a title below.</footer>",
    )


# ═══════════════════════════════════════════════════════════════════════
#  Sources
# ═══════════════════════════════════════════════════════════════════════

def sources_menu_text() -> str:
    return f"🌐  <b>BROWSE BY SOURCE</b>\n{LINE}\n"


def sources_screen(sources: list[tuple[str, str, str]]) -> TelegramScreen:
    lines = [
        f"🌐  <b>BROWSE BY SOURCE</b>\n{LINE}\n",
        "Select a source to explore its latest releases:\n",
    ]
    rich_items = []
    for name, desc, emoji in sources:
        lines.append(f"{BULLET} {emoji} <b>{html.escape(name)}</b> — {html.escape(desc)}")
        rich_items.append(
            f"<li>{emoji} <b>{html.escape(name)}</b> — {html.escape(desc)}</li>"
        )
    lines.append(
        f"\n<i>💡 Tip: <code>/browser_source &lt;source&gt;</code> to jump in directly.</i>"
    )
    rich = (
        "<h1>🌐 Browse by Source</h1>"
        "<p>Explore the latest episodes from your favourite providers.</p>"
        f"<details open><summary>Available sources {DOT} {len(sources)}</summary>"
        f"<ul>{''.join(rich_items)}</ul></details>"
        "<footer>Tip: /browser_source &lt;source&gt; opens a provider directly.</footer>"
    )
    return TelegramScreen("\n".join(lines), rich)


def source_page_screen(source_name: str, page: int) -> TelegramScreen:
    safe_source = html.escape(source_name)
    return TelegramScreen(
        (
            f"🌐  <b>{safe_source}</b>  {DOT}  Recent Releases\n"
            f"{LINE}\n\n"
            f"<i>Page {page} — tap a title for episodes &amp; downloads:</i>"
        ),
        (
            f"<h1>🌐 {safe_source}</h1><h2>Recent Releases</h2>"
            f"<p><b>Page {page}</b></p><footer>Tap a title for episodes and downloads.</footer>"
        ),
    )


# ═══════════════════════════════════════════════════════════════════════
#  Series / Movie Detail
# ═══════════════════════════════════════════════════════════════════════

def series_detail_screen(series: Any, source: str) -> TelegramScreen:
    title = html.escape(series.title)
    source_safe = html.escape(source)
    genres = html.escape(", ".join(series.genres[:6])) if series.genres else ""
    description = html.escape(str(series.description or "").strip())
    if len(description) > 350:
        description = description[:347].rstrip() + "…"

    text = (
        f"📺  <b>{title}</b>\n"
        f"{LINE}\n"
        f"<i>Source: {source_safe}</i>\n"
    )
    if genres:
        text += f"\n🏷  {genres}\n"
    if description:
        text += f"\n<blockquote>{description}</blockquote>\n"

    if not series.seasons:
        text += f"\n<i>⚠ No episodes found on this page.</i>"
        rich_tail = "<blockquote>⚠ No episodes found on this page.</blockquote>"
    else:
        text += (
            f"\n<b>{series.season_count} Season(s)</b> {DOT} {series.total_episodes} episodes\n\n"
            f"<i>Select a season:</i>"
        )
        rich_tail = (
            f"<h2>Select a Season</h2><p><b>{series.season_count}</b> season(s) {DOT} "
            f"<b>{series.total_episodes}</b> episodes</p>"
        )

    rich = f"<h1>📺 {title}</h1><p>Source: {source_safe}</p>"
    if genres:
        rich += f"<p>🏷 {genres}</p>"
    if description:
        rich += f"<details><summary>Synopsis</summary><p>{description}</p></details>"
    rich += rich_tail
    return TelegramScreen(text, rich)


def movie_detail_screen(movie: Any) -> TelegramScreen:
    title = html.escape(movie.title)
    genres = html.escape(", ".join(movie.genres[:6])) if movie.genres else ""
    description = html.escape(str(movie.description or "").strip())
    if len(description) > 350:
        description = description[:347].rstrip() + "…"

    text = f"🎬  <b>{title}</b>\n{LINE}\n"
    rich = f"<h1>🎬 {title}</h1>"
    if genres:
        text += f"\n🏷  {genres}\n"
        rich += f"<p>🏷 {genres}</p>"
    if description:
        text += f"\n<blockquote>{description}</blockquote>\n"
        rich += f"<details><summary>Synopsis</summary><p>{description}</p></details>"
    text += f"\n<i>Select quality to download:</i>"
    rich += "<h2>Select Quality</h2><footer>Choose one, all, or multiple qualities.</footer>"
    return TelegramScreen(text, rich)


# ═══════════════════════════════════════════════════════════════════════
#  Seasons / Episodes
# ═══════════════════════════════════════════════════════════════════════

def season_screen(title: str, season: int, episode_count: int) -> TelegramScreen:
    title = html.escape(title)
    fallback = (
        f"📺  <b>{title}</b>\n"
        f"{LINE}\n"
        f"Season {season}  {DOT}  {episode_count} episode(s)\n\n"
        f"<i>Select an episode:</i>"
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
        f"▶  <b>{title}</b>\n{LINE}\n\n<i>Select quality to download:</i>",
        f"<h1>▶ {title}</h1><h2>Select Quality</h2>"
        "<footer>Choose one, all, or multiple qualities.</footer>",
    )


# ═══════════════════════════════════════════════════════════════════════
#  Multi-Quality Picker
# ═══════════════════════════════════════════════════════════════════════

def multi_quality_screen(mask: str, labels: dict[str, tuple[str, str]]) -> TelegramScreen:
    selected = [labels[code][0] for code in "471k" if code in mask]
    summary = " {0} ".format(DOT).join(selected) if selected else "None"
    fallback = (
        f"✦  <b>MULTI-QUALITY DOWNLOAD</b>\n"
        f"{LINE}\n\n"
        f"<b>Selected:</b> {summary}\n\n"
        f"<i>Toggle qualities, then start the download:</i>"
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
        "<h1>✦ Multi-Quality Download</h1>"
        f"<p><b>Selected:</b> {html.escape(summary)}</p>"
        f"<ul>{''.join(items)}</ul>"
        "<footer>Toggle qualities, then tap Download Selected.</footer>"
    )
    return TelegramScreen(fallback, rich)


# ═══════════════════════════════════════════════════════════════════════
#  Progress Bars
# ═══════════════════════════════════════════════════════════════════════

def progress_bar(pct: float, length: int = 20) -> str:
    filled = round(length * pct / 100)
    return BAR_FILL * filled + BAR_EMPTY * (length - filled)
