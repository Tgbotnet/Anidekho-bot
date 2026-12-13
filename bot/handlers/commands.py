"""Slash command handlers."""

import asyncio
import logging
import os
from pathlib import Path
import re

from bot.telegram import Client, enums
from bot.telegram.types import Message

from bot.keyboards import main_menu
from bot.auth import require_approved, require_owner
from bot.presentation import format_episode_post_caption
from bot.ui import (
    TelegramScreen,
    about_screen,
    edit_screen,
    extract_photo_file_id,
    help_screen,
    reply_screen,
    send_screen,
    welcome_screen,
)
from bot.reactions import (
    REACTION_ACTION_REQUIRED,
    REACTION_COMPLETE,
    REACTION_DELIVERED,
    REACTION_FAILED,
    REACTION_PARTIAL,
    REACTION_PROCESSING,
    react_to_message,
)
import bot.logger

log = logging.getLogger(__name__)

_START_PIC_FILE_ID_CACHE: dict[str, str] = {}
_ASSETS_DIR = Path(__file__).resolve().parent.parent.parent / "assets"
_FALLBACK_START_URL = "https://images.unsplash.com/photo-1578632767115-351597cf2477?w=1000&auto=format&fit=crop"


def clear_start_pic_cache() -> None:
    """Drop cached welcome banner Telegram file_ids (e.g. when /startpic changes)."""
    _START_PIC_FILE_ID_CACHE.clear()


def _run_bg(coro, label: str) -> None:
    """Run non-critical side effects without delaying the command reply."""
    try:
        task = asyncio.create_task(coro)
    except RuntimeError:
        try:
            coro.close()
        except Exception:
            pass
        return

    def _done(t: asyncio.Task) -> None:
        try:
            exc = t.exception()
            if exc is not None:
                log.debug("Background %s failed: %s", label, exc)
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    task.add_done_callback(_done)


def _pic_cache_key(pic: str) -> str:
    """Return a stable cache key for local files or URLs, or '' for direct file_ids."""
    if not pic:
        return ""
    try:
        if os.path.isfile(pic):
            st = os.stat(pic)
            return f"file:{pic}:{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        pass
    if pic.startswith(("http://", "https://")):
        return f"url:{pic}"
    return ""


def _default_start_pic() -> str:
    """Prefer the smaller JPEG welcome asset over the 1.9 MB PNG for faster first upload."""
    for name in ("welcome.jpg", "welcome.png"):
        candidate = _ASSETS_DIR / name
        if candidate.is_file():
            return str(candidate)
    return _FALLBACK_START_URL


def _start_caption(user_mention: str) -> str:
    """Legacy HTML fallback shared by /start and the Home callback."""
    return welcome_screen(user_mention).text


def _start_markup(main_channel: str):
    """Buttons shown on the /start welcome screen."""
    from bot.telegram.types import InlineKeyboardMarkup, InlineKeyboardButton
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("▸ Recent", callback_data="rp:1"),
            InlineKeyboardButton("▸ Sources", callback_data="bs:menu"),
            InlineKeyboardButton("▸ Genres", callback_data="m:genres"),
        ],
        [
            InlineKeyboardButton("📅 Schedule", callback_data="sch:today:1"),
            InlineKeyboardButton("📡 Channel", url=main_channel),
        ],
        [
            InlineKeyboardButton("▸ About", callback_data="start:about"),
            InlineKeyboardButton("▸ Help", callback_data="start:help"),
        ],
    ])


def _screen_markup(main_channel: str):
    """About / Help screens: a way back to the menu."""
    from bot.telegram.types import InlineKeyboardMarkup, InlineKeyboardButton
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📡  Channel", url=main_channel)],
        [InlineKeyboardButton("◂ Menu", callback_data="start:home")],
    ])


async def _home_channel(db) -> str:
    """Channel link used by the /start screens (main link → invite → default)."""
    main_link = await db.get_config("main_channel_link") if db else None
    invite_link = await db.get_config("channel_invite_link") if db else None
    return main_link or invite_link or "https://t.me/animedekho"


async def _welcome_screen(db, user_mention: str):
    """Return custom owner text or the native rich-message welcome screen."""
    try:
        custom = await db.get_start_msg() if db else None
    except Exception as e:
        log.debug("start message lookup failed: %s", e)
        custom = None
    if custom and custom.strip():
        return TelegramScreen(custom.replace("{mention}", user_mention))
    return welcome_screen(user_mention)


async def _welcome_caption(db, user_mention: str) -> str:
    """Owner-authored /start text (config ``START_MSG`` / DB ``start_msg``).

    config.py documents the ``{mention}`` placeholder; when nothing is set the
    default streaming welcome is used (issue #35: custom text never showed).
    """
    return (await _welcome_screen(db, user_mention)).text


async def cmd_start(client: Client, message: Message):
    user = message.from_user
    user_id = user.id if user else 0

    from bot.database import db

    # Check for deep link parameters (file requests from library or channel join)
    args = (message.text or "").split(maxsplit=1)
    if len(args) > 1:
        if db and user_id:
            if await db.is_banned(user_id):
                await message.reply_text("⛔ You are banned from using this bot.")
                return
            _run_bg(
                db.track_bot_user(user_id, user.username or "", user.first_name or ""),
                "track_bot_user",
            )
        raw_arg = args[1].strip()
        from utils.helpers import decode_file_param
        param = decode_file_param(raw_arg)
        if param.startswith(("get_t_", "join_t_", "dl_t_")) or not param.startswith(("get_", "join_", "dl_")):
            try:
                from bot.slug_store import resolve_slug_async
                resolved = await resolve_slug_async(param)
                if resolved and resolved.startswith(("get_", "join_", "dl_")):
                    param = resolved
            except Exception:
                pass
        if param.startswith("get_"):
            await _handle_file_request(client, message, param)
            return
        elif param.startswith("join_"):
            slug = param[5:]
            try:
                from bot.slug_store import resolve_slug_async
                slug = await resolve_slug_async(slug)
            except Exception:
                pass
            await _handle_channel_join_request(client, message, slug)
            return
        elif param.startswith("dl_"):
            # Issue #33: gated ⬇ DOWNLOAD button on channel posts.
            await _handle_gated_download(client, message, param)
            return

    # Fetch ban state and welcome UI config concurrently to minimize DB latency.
    is_banned_user = False
    main_link = None
    invite_link = None
    custom_start_msg = None
    start_pic = None
    cached_pic_doc = None

    if db:
        async def _safe(coro, default=None):
            try:
                return await coro
            except Exception as e:
                log.debug("start lookup failed: %s", e)
                return default

        results = await asyncio.gather(
            _safe(db.is_banned(user_id), False) if user_id else asyncio.sleep(0, result=False),
            _safe(db.get_config("main_channel_link")),
            _safe(db.get_config("channel_invite_link")),
            _safe(db.get_start_msg()),
            _safe(db.get_start_pic()),
            _safe(db.get_config("cached_start_pic")),
        )
        is_banned_user, main_link, invite_link, custom_start_msg, start_pic, cached_pic_doc = results

    if is_banned_user:
        await message.reply_text("⛔ You are banned from using this bot.")
        return

    if db and user_id:
        _run_bg(
            db.track_bot_user(user_id, user.username or "", user.first_name or ""),
            "track_bot_user",
        )
    if bot.logger.bot_logger and user:
        _run_bg(
            bot.logger.bot_logger.log_bot_start(user.id, user.username or user.first_name),
            "log_bot_start",
        )

    first_name = user.first_name if user else "Friend"
    user_mention = (
        f"<a href='tg://user?id={user_id}'>{re.sub(r'[<>&]', '', first_name)}</a>"
        if user_id
        else (first_name or "Friend")
    )

    main_chan = main_link or invite_link or "https://t.me/animedekho"
    modern_markup = _start_markup(main_chan)
    if custom_start_msg and str(custom_start_msg).strip():
        screen = TelegramScreen(str(custom_start_msg).replace("{mention}", user_mention))
    else:
        screen = welcome_screen(user_mention)

    default_pic = _default_start_pic()
    from utils.helpers import resolve_photo_source

    sent = False
    for pic in dict.fromkeys(p for p in (start_pic, default_pic) if p):
        cache_key = _pic_cache_key(pic)
        cached_file_id = _START_PIC_FILE_ID_CACHE.get(cache_key) if cache_key else None
        if not cached_file_id and cache_key and isinstance(cached_pic_doc, dict):
            if cached_pic_doc.get("source") == cache_key and isinstance(cached_pic_doc.get("file_id"), str):
                cached_file_id = cached_pic_doc["file_id"]
                _START_PIC_FILE_ID_CACHE[cache_key] = cached_file_id

        if cached_file_id:
            try:
                await reply_screen(
                    message,
                    screen,
                    photo=cached_file_id,
                    reply_markup=modern_markup,
                )
                sent = True
                break
            except Exception as ce:
                log.debug("Cached start banner file_id failed (%s); re-uploading", ce)
                _START_PIC_FILE_ID_CACHE.pop(cache_key, None)

        src = resolve_photo_source(pic)
        try:
            sent_msg = await reply_screen(
                message,
                screen,
                photo=src,
                reply_markup=modern_markup,
            )
            sent = True
            if cache_key:
                fid = extract_photo_file_id(sent_msg)
                if fid:
                    _START_PIC_FILE_ID_CACHE[cache_key] = fid
                    if db:
                        _run_bg(
                            db.set_config("cached_start_pic", {"source": cache_key, "file_id": fid}),
                            "cache_start_pic",
                        )
            break
        except Exception as pe:
            # Issue #35: a START_PIC Telegram refuses (bad file_id, dead
            # URL, missing file) must degrade — never swallow /start.
            log.warning("Start banner %s failed (%s) — trying the next one", str(pic)[:80], pe)
        finally:
            if hasattr(src, "close"):
                try:
                    src.close()
                except Exception:
                    pass

    if not sent:
        await reply_screen(message, screen, reply_markup=modern_markup)
    return


async def start_callback(client: Client, query):
    """Handle modern start menu callbacks (About, Help, Home)."""
    data = query.data
    from bot.database import db

    if data == "start:about":
        screen = about_screen()
        markup = _screen_markup(await _home_channel(db))
    elif data == "start:help":
        from bot.emojis import LINE, BULLET
        text = (
            f"<b>H E L P</b>\n{LINE}\n\n"
            f"<blockquote><b>▸ Everyday</b>\n"
            f"{BULLET} /start — Main menu\n"
            f"{BULLET} /search &lt;anime&gt; — Find series &amp; movies\n"
            f"{BULLET} /browser_source — Browse releases by source\n"
            f"{BULLET} /schedule — Today's airing schedule\n"
            f"{BULLET} /help — This guide\n\n"
            f"<b>▸ Owner &amp; Admin</b>\n"
            f"{BULLET} /settings — Control panel\n"
            f"{BULLET} /commands — Command catalog\n"
            f"{BULLET} /source — Default download source\n"
            f"{BULLET} /automonitor — Auto-download new episodes\n"
            f"{BULLET} /mapchannel — Route series to channels\n"
            f"{BULLET} /linkgate — Gate the DOWNLOAD button\n"
            f"{BULLET} /thumbuser · /thumblogo — Thumbnail branding\n"
            f"{BULLET} /startpic · /setthumb — Banner &amp; file art\n"
            f"{BULLET} /setdump — Dump storage channel</blockquote>\n\n"
            "<i>Tap below to go back.</i>"
        )
        markup = _screen_markup(await _home_channel(db))
        screen = TelegramScreen(text, help_screen(owner=True).rich_text)
    else:  # start:home
        user = query.from_user
        user_id = user.id if user else 0
        first_name = user.first_name if user else "Friend"
        user_mention = f"<a href='tg://user?id={user_id}'>{re.sub(r'[<>&]', '', first_name)}</a>" if user_id else (first_name or "Friend")
        markup = _start_markup(await _home_channel(db))
        screen = await _welcome_screen(db, user_mention)

    try:
        if query.message.photo:
            # A media message cannot become an embedded rich message in place.
            await query.message.delete()
            await send_screen(
                client,
                query.message.chat.id,
                screen,
                reply_markup=markup,
            )
        else:
            await edit_screen(query.message, screen, reply_markup=markup)
        await query.answer()
    except Exception as e:
        log.debug("Start callback edit error: %s", e)
        await query.answer()


@require_approved
async def cmd_help(client: Client, message: Message):
    # Local import: `settings` was referenced without ever being imported,
    # which made /help raise NameError for every user (issue #33 finding).
    from config.settings import settings
    from bot.emojis import BULLET
    is_owner_user = message.from_user and message.from_user.id == settings.bot.owner_id
    owner_help = (
        "\n\n<b>▸ Owner &amp; Admin</b>\n"
        f"{BULLET} /settings — Control panel &amp; live toggles\n"
        f"{BULLET} /commands — Categorized command guide\n"
        f"{BULLET} /stats — VPS stats &amp; network speed\n"
        f"{BULLET} /health — System health &amp; diagnostics\n"
        f"{BULLET} /users — Registered users\n"
        f"{BULLET} /broadcast · /pbroadcast · /dbroadcast — Announcements\n"
        f"{BULLET} /ban · /uban — Ban or unban a user\n"
        f"{BULLET} /fsub · /fsub_mod — Force-subscribe\n"
        f"{BULLET} /source — Default download source\n"
        f"{BULLET} /linkgate · /endsticker — Channel post extras\n"
        f"{BULLET} /thumbuser · /thumblogo — Thumbnail branding\n"
        f"{BULLET} /setdump — Dump storage channel\n"
        f"{BULLET} /ai — Autonomous AI agent\n"
        f"{BULLET} /addbot — Child worker bots\n"
        f"{BULLET} /delete — Delete a series or file"
    ) if is_owner_user else ""

    await reply_screen(message, help_screen(owner_help, owner=bool(is_owner_user)))


@require_approved
async def cmd_search(client: Client, message: Message):
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.reply_text(
            "🔍 Usage: <code>/search &lt;anime name&gt;</code>\n"
            "Or simply type the anime name directly in chat!",
            parse_mode=enums.ParseMode.HTML,
        )
        return

    from bot.handlers.messages import do_search
    query = parts[1].strip()
    await do_search(client, message, query)


@require_owner
async def cmd_autosearch(client: Client, message: Message):
    """Toggle direct anime name typing search in chat (Issue #9)."""
    from bot.database import db
    if not db:
        await message.reply_text("⚠️ Database is not connected.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) > 1:
        arg = parts[1].strip().lower()
        if arg in ("on", "enable", "true", "yes", "1"):
            await db.set_auto_search(True)
            await message.reply_text(
                "✅ <b>Direct Anime Name Chat Search:</b> <code>ENABLED</code>\n"
                "Users can search by typing anime names directly in chat.",
                parse_mode=enums.ParseMode.HTML,
            )
            return
        elif arg in ("off", "disable", "false", "no", "0"):
            await db.set_auto_search(False)
            await message.reply_text(
                "❌ <b>Direct Anime Name Chat Search:</b> <code>DISABLED</code>\n"
                "Chat typing will not trigger search. Users must use <code>/search &lt;name&gt;</code>.",
                parse_mode=enums.ParseMode.HTML,
            )
            return

    # Toggle if no argument provided
    curr = await db.get_auto_search()
    new_val = not curr
    await db.set_auto_search(new_val)
    status_str = "ENABLED ✅ (Direct typing triggers search)" if new_val else "DISABLED ❌ (Search only via /search)"
    await message.reply_text(
        f"⚙️ <b>Auto Chat Search is now:</b> <code>{status_str}</code>\n"
        f"Usage: <code>/autosearch on</code> or <code>/autosearch off</code>",
        parse_mode=enums.ParseMode.HTML,
    )


async def _handle_gated_download(client: Client, message: Message, param: str):
    """Issue #33: gate the ⬇ DOWNLOAD button behind a second channel.

    1. Force-subscribe check (existing timer/standard link flow).
    2. Link gate check — join-request / timer / plain link to the gate channel.
    3. Once through, reveal the real 480p · 720p · 1080p buttons.
    """
    from bot.database import db
    import html as htmlmod
    from bot.linkgate import decode_gate_param, gate_prompt
    from bot.telegram.types import InlineKeyboardMarkup, InlineKeyboardButton

    if not db:
        await message.reply_text("⚠️ Database not available.")
        return

    user = message.from_user
    user_id = user.id if user else 0
    slug, season = decode_gate_param(param)
    try:
        from bot.slug_store import resolve_slug_async
        slug = await resolve_slug_async(slug)
    except Exception:
        pass
    if not slug:
        await message.reply_text("⚠️ Invalid download link.")
        return

    # Fallback: check if slug was truncated from an older link
    if db:
        doc = await db.files.find_one({"series_slug": slug})
        if not doc:
            clean_slug = slug.strip("-_")
            if len(clean_slug) >= 5:
                try:
                    prefix_doc = await db.files.find_one({
                        "series_slug": {"$regex": f"^{re.escape(clean_slug)}", "$options": "i"}
                    })
                    if prefix_doc and prefix_doc.get("series_slug"):
                        slug = prefix_doc["series_slug"]
                except Exception:
                    pass

    # 1. Force-subscribe (existing behaviour, unchanged). `retry_param` must be
    #    the *encoded* form — that's what lands in the ?start= URL.
    from bot.fsub import check_fsub, send_fsub_prompt
    from utils.helpers import encode_file_param
    is_sub, f_text, f_markup = await check_fsub(client, user_id, retry_param=encode_file_param(param))
    if not is_sub:
        await send_fsub_prompt(message, f_text, f_markup)
        return

    # 2. Link gate (issue #33) — returns None once the user is through.
    prompt = await gate_prompt(client, user_id, slug, season)
    if prompt is not None:
        text, markup = prompt
        await message.reply_text(text, parse_mode=enums.ParseMode.HTML, reply_markup=markup)
        return

    # 3. Through the gate → show the real quality buttons.
    from bot.library import qualities_for_series, build_quality_buttons
    qualities = await qualities_for_series(slug)
    if not qualities:
        await message.reply_text("❌ No files found for this series yet.")
        return

    is_movie = "movie" in slug.lower()
    try:
        doc = await db.files.find_one({"series_slug": slug})
        title = (doc or {}).get("series_title") or slug
    except Exception:
        title = slug

    bot_me = getattr(client, "me", None)
    b_name = bot_me.username if bot_me and bot_me.username else "bot"
    text = (
        f"📺 <b>{htmlmod.escape(title)}</b>\n"
        f"<b>──────────────────────</b>\n\n"
        f"<blockquote>• {'Movie' if is_movie else f'Season {season:02d}'} | "
        f"Quality - {', '.join(qualities)} | #Official</blockquote>\n\n"
        "📊 <b>Select quality to download:</b>"
    )
    markup = build_quality_buttons(
        qualities, slug, is_movie=is_movie, bot_username=b_name,
    )
    buttons = list(markup.inline_keyboard)
    buttons.append([InlineKeyboardButton("🔙 Menu", url=f"https://t.me/{b_name}?start=start")])

    try:
        await message.reply_text(
            text,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
        )
    except Exception as e:
        log.warning("Gated download reply failed for %s: %s", slug, e)
        await message.reply_text(f"❌ Could not open the download menu: <code>{htmlmod.escape(str(e)[:160])}</code>",
                                 parse_mode=enums.ParseMode.HTML)


async def _handle_channel_join_request(client: Client, message: Message, series_slug: str):
    """Generate a 2-minute temporary invite link to the mapped series channel."""
    from bot.database import db
    import html as htmlmod
    if not db:
        await message.reply_text("⚠️ Database not available.")
        return

    user = message.from_user
    user_id = user.id if user else 0

    try:
        from bot.slug_store import resolve_slug_async
        series_slug = await resolve_slug_async(series_slug)
    except Exception:
        pass

    if db:
        clean_slug = series_slug.strip("-_")
        if len(clean_slug) >= 5:
            try:
                ch_doc = await db.channels.find_one({
                    "series_slug": {"$regex": f"^{re.escape(clean_slug)}", "$options": "i"}
                })
                if ch_doc and ch_doc.get("series_slug"):
                    series_slug = ch_doc["series_slug"]
            except Exception:
                pass

    from bot.fsub import check_fsub, create_timer_invite_link, send_fsub_prompt
    from utils.helpers import encode_file_param
    sec_retry_param = encode_file_param(f"join_{series_slug}")
    is_sub, f_text, f_markup = await check_fsub(client, user_id, retry_param=sec_retry_param)
    if not is_sub:
        await send_fsub_prompt(message, f_text, f_markup)
        return

    mapping = await db.get_channel_mapping(series_slug)
    if not mapping or not mapping.get("channel_id"):
        await message.reply_text("⚠️ No dedicated channel found for this series.")
        return

    channel_id = mapping["channel_id"]
    series_title = mapping.get("series_title", series_slug)

    # Determine retry URL
    bot_username = getattr(getattr(client, "me", None), "username", None)
    if not bot_username:
        try:
            me = await client.get_me()
            bot_username = me.username or ""
        except Exception:
            bot_username = ""
    retry_url = f"https://t.me/{bot_username}?start={sec_retry_param}" if bot_username else ""

    from bot.telegram.types import InlineKeyboardMarkup, InlineKeyboardButton

    # Generate 2-minute timer link (Anti-Copyright Protection)
    timer_link = await create_timer_invite_link(
        client,
        channel_id,
        expire_seconds=120,
        member_limit=1,
        name=f"Join {series_slug[:15]}",
    )
    if not timer_link and mapping.get("invite_link"):
        timer_link = mapping["invite_link"]

    if not timer_link:
        buttons = []
        if retry_url:
            buttons.append([InlineKeyboardButton("🔄 Try Again", url=retry_url)])
        await message.reply_text(
            "⚠️ <b>Failed to generate temporary invite link.</b>\n\n"
            "Unable to generate a 2-minute expiring link for this series channel right now.\n"
            "Please click the <b>Try Again</b> button below to re-generate your link!",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
        )
        return

    buttons = [
        [InlineKeyboardButton("🚀 Join Series Channel", url=timer_link)],
    ]
    if retry_url:
        buttons.append([InlineKeyboardButton("🔄 Try Again", url=retry_url)])
    sent_msg = await message.reply_text(
        f"📺 <b>Dedicated Series Channel:</b> {htmlmod.escape(series_title)}\n\n"
        f"⏳ <b>Temporary Invite Link:</b>\n"
        f"This invite link will automatically expire in <b>2 minutes</b>!\n\n"
        f"Click the button below to join:",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(buttons),
    )


async def _handle_file_request(client: Client, message: Message, param: str):
    """Handle deep link file requests from main channel.

    Format: get_<slug>_<quality>_<episode_key>
    Example: get_naruto-shippuden_720p_S1E01
    """
    await react_to_message(message, REACTION_PROCESSING)
    from bot.library import library_manager
    from bot.database import db

    if not library_manager:
        await message.reply_text("⚠️ Library not initialized.")
        await react_to_message(message, REACTION_FAILED)
        return

    user = message.from_user
    user_id = user.id if user else 0

    # FSub verification (with timer link support)
    from bot.fsub import check_fsub, send_fsub_prompt
    is_sub, f_text, f_markup = await check_fsub(client, user_id, retry_param=param)
    if not is_sub:
        await send_fsub_prompt(message, f_text, f_markup)
        await react_to_message(message, REACTION_ACTION_REQUIRED)
        return

    # Parse: get_<slug>_<quality>_<ep_key>
    raw = param[4:]  # strip "get_"

    # Match episode key at the end (S\d+E\d+|movie|all|\d+) with extended quality formats (Issue #20 - Bug 19)
    m = re.match(
        r"^(.+?)_((?:480|720|1080|2160|\d{3,4})p?(?:[\s_.-]?(?:hq|hevc|x265|x264|10-?bit|web-?dl|hdrip|dvdrip))*|4k|auto)_(s\d+e\d+|movie|all|\d+)$",
        raw,
        re.IGNORECASE,
    )
    if m:
        series_slug = m.group(1)
        quality = m.group(2)
        episode_key = m.group(3)
    else:
        # Fallback to rsplit: <slug>_<quality>_<episode_key>
        parts = raw.rsplit("_", 2)
        if len(parts) == 3 and re.match(r"^(s\d+e\d+|movie|all|\d+)$", parts[2], re.IGNORECASE):
            series_slug, quality, episode_key = parts[0], parts[1], parts[2]
        else:
            # Fallback for old truncated links (where quality/episode was cut off by Telegram 64-char limit)
            clean_raw = raw.strip("-_")
            found_doc = None
            if db and len(clean_raw) >= 5:
                try:
                    found_doc = await db.files.find_one({
                        "series_slug": {"$regex": f"^{re.escape(clean_raw)}", "$options": "i"}
                    })
                except Exception:
                    pass
            if found_doc:
                series_slug = found_doc["series_slug"]
                from utils.helpers import slug_to_title
                import html as htmlmod
                series_title = found_doc.get("series_title") or slug_to_title(series_slug)
                from bot.library import qualities_for_series, build_quality_buttons
                quals = await qualities_for_series(series_slug)
                is_movie = "movie" in series_slug.lower()
                q_markup = build_quality_buttons(quals, series_slug, is_movie=is_movie)
                await message.reply_text(
                    f"📺 <b>{htmlmod.escape(series_title)}</b>\n\n"
                    f"⚠️ <i>You tapped an older link format. Please select your quality below:</i>",
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=q_markup,
                )
                await react_to_message(message, REACTION_ACTION_REQUIRED)
                return
            await message.reply_text("⚠️ Invalid file link format.")
            await react_to_message(message, REACTION_FAILED)
            return

    try:
        from bot.slug_store import resolve_slug_async
        series_slug = await resolve_slug_async(series_slug)
    except Exception:
        pass

    import html as htmlmod
    from utils.helpers import slug_to_title
    title = slug_to_title(series_slug)
    # Prefer the real stored title: slug_to_title mangles names like
    # "Ranma ½" (slug ranma-1-2) into "Ranma 1 2" (issue #30 caption).
    try:
        if db:
            _doc = await db.files.find_one({"series_slug": series_slug})
            _stored = (_doc or {}).get("series_title") or ""
            if _stored and len(_stored.strip()) >= 3:
                title = _stored.strip()
    except Exception:
        pass
    bot_me = getattr(client, "me", None)
    b_name = bot_me.username if bot_me and bot_me.username else "bot"

    # Handle fetching ALL episodes
    if episode_key.lower() == "all":
        query = {"series_slug": series_slug}
        if quality.lower() in ("4k", "2160p", "2160"):
            query["quality"] = {
                "$in": [
                    "4K", "4k", "2160p", "2160P", "2160",
                    "1080p HQ", "1080p HQ x265", "1080p 10-Bit", "1080p 10bit",
                    "1080p x265", "1080p HEVC",
                ]
            }
        else:
            query["quality"] = {"$regex": f"^{re.escape(quality)}$", "$options": "i"}

        cursor = db.files.find(query)
        all_files = await cursor.to_list(length=None)
        if not all_files:
            all_files = await db.files.find({"series_title": {"$regex": f"^{re.escape(title)}$", "$options": "i"}}).to_list(length=None)

        if quality.lower() in ("4k", "2160p", "2160") and all_files:
            from utils.anime_match import is_4k_satisfying
            all_files = [f for f in all_files if is_4k_satisfying(f.get("quality", ""), size=f.get("file_size"))]

        if not all_files:
            await message.reply_text("❌ No files found for this series.")
            await react_to_message(message, REACTION_FAILED)
            return

        from bot.library import _ep_sort_key
        all_files.sort(key=lambda x: _ep_sort_key(x["episode_key"]))

        status_msg = await message.reply_text(f"📤 Sending {len(all_files)} episodes...")
        from bot.auto_delete import auto_delete_service
        from utils.helpers import encode_file_param
        upload_mode = await db.get_upload_mode() if db else "video"
        delivered = 0

        for f in all_files:
            ep_key = f["episode_key"]
            file_id = f["file_id"]
            q_label = f.get("quality", quality)
            caption = format_episode_post_caption(
                title, q_label, ep_key, is_movie=str(ep_key).lower() == "movie",
            )
            sent_msg = None
            if upload_mode == "document":
                try:
                    sent_msg = await message.reply_document(document=file_id, caption=caption, parse_mode=enums.ParseMode.HTML)
                except Exception:
                    try:
                        sent_msg = await message.reply_video(video=file_id, caption=caption, parse_mode=enums.ParseMode.HTML)
                    except Exception as e:
                        log.error("Failed to send %s: %s", ep_key, e)
            else:
                try:
                    sent_msg = await message.reply_video(video=file_id, caption=caption, parse_mode=enums.ParseMode.HTML)
                except Exception:
                    try:
                        sent_msg = await message.reply_document(document=file_id, caption=caption, parse_mode=enums.ParseMode.HTML)
                    except Exception as e:
                        log.error("Failed to send %s: %s", ep_key, e)

            if sent_msg:
                delivered += 1
            await asyncio.sleep(0.4)

        await react_to_message(
            message,
            REACTION_COMPLETE if delivered == len(all_files) else REACTION_PARTIAL if delivered else REACTION_FAILED,
        )
        await status_msg.delete()
        return

    # Normal single-file logic
    cached = await db.find_cached_file(series_slug, episode_key, quality)
    file_id = cached.get("file_id") if cached else await library_manager.get_file(series_slug, quality, episode_key)
    if not file_id:
        await message.reply_text("❌ File not found in library.")
        await react_to_message(message, REACTION_FAILED)
        return

    # Send the file
    sent_msg = None
    delivered = False
    try:
        from bot.emojis import get_emoji
        from utils.helpers import encode_file_param
        upload_mode = await db.get_upload_mode() if db else "video"
        is_mov = bool(episode_key.lower() == "movie")
        media_icon = get_emoji("movie", "🎬") if is_mov else get_emoji("tv", "📺")
        caption = format_episode_post_caption(
            title, quality, episode_key, is_movie=is_mov, media_icon=media_icon,
        )

        if upload_mode == "document":
            try:
                sent_msg = await message.reply_document(
                    document=file_id,
                    caption=caption,
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception:
                sent_msg = await message.reply_video(
                    video=file_id,
                    caption=caption,
                    parse_mode=enums.ParseMode.HTML,
                )
        else:
            try:
                sent_msg = await message.reply_video(
                    video=file_id,
                    caption=caption,
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception:
                sent_msg = await message.reply_document(
                    document=file_id,
                    caption=caption,
                    parse_mode=enums.ParseMode.HTML,
                )

        delivered = True
        await react_to_message(message, REACTION_DELIVERED)

        # Log download
        if db and user:
            await db.log_download(
                user_id=user.id,
                series_slug=series_slug,
                episode=episode_key,
                quality=quality,
                file_id=file_id,
            )

        pass

    except Exception as e:
        log.error("Failed to send library file: %s", e)
        await message.reply_text("⚠️ Could not deliver file. Please try again.")
        await react_to_message(message, REACTION_DELIVERED if delivered else REACTION_FAILED)
