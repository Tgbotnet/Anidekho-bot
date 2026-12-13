"""Unified /connect Hub — interactive connection center for channels, worker bots,
userbot sessions, external APIs, proxy, and streaming sources.
"""

from __future__ import annotations

import asyncio
import html as htmlmod
import logging
import os
import time
from typing import Any

from bot.telegram import Client, enums
from bot.telegram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from bot.auth import is_owner, require_owner
from bot.emojis import BULLET, DOT, LINE
from bot.ui import TelegramScreen, edit_screen, reply_screen

log = logging.getLogger(__name__)

_INPUT_TTL_SECS = 300.0
_CONNECT_INPUTS: dict[int, dict[str, Any]] = {}

_QUALITY_CYCLE = ("all", "480p", "720p", "1080p", "4k")

_PROMPT_GUIDES: dict[str, tuple[str, str, bool]] = {
    "dump": (
        "📥 Connect Dump Channel",
        "Send the storage dump channel ID (e.g. <code>-1001234567890</code>) or <code>off</code> to clear.",
        False,
    ),
    "fsub": (
        "🔒 Connect ForceSub Channel",
        "Send the ForceSub channel ID or <code>@username</code> (e.g. <code>-1001234567890</code>), or <code>off</code> to disable.",
        False,
    ),
    "linkgate": (
        "🚪 Connect LinkGate Channel",
        "Send <code>&lt;channel_id_or_@user&gt; [request|timer|link]</code>, or <code>off</code> to disable.",
        False,
    ),
    "channellink": (
        "🔗 Set Main Channel Invite Link",
        "Send the public or invite URL (e.g. <code>https://t.me/YourChannel</code>).",
        False,
    ),
    "ongoing": (
        "📡 Connect Ongoing Notification Channel",
        "Send the ongoing channel ID (e.g. <code>-1001234567890</code>) or <code>off</code> to disable.",
        False,
    ),
    "mapchannel": (
        "📺 Map Series to Dedicated Channel",
        "Send <code>&lt;series-slug&gt; &lt;channel_id&gt; [invite_link]</code>.",
        False,
    ),
    "addbot": (
        "🤖 Connect Child Worker Bot",
        "Send <code>&lt;bot_token&gt; [480p|720p|1080p|4k|all]</code>.\n<i>Your message will be deleted immediately for security.</i>",
        True,
    ),
    "session": (
        "🔑 Connect Userbot String Session",
        "Paste your Pyrogram String Session.\n<i>Your message will be deleted immediately for security.</i>",
        True,
    ),
}


def has_pending_connect_input(user_id: int) -> bool:
    """Return True if *user_id* has an active non-expired /connect input prompt."""
    entry = _CONNECT_INPUTS.get(user_id)
    if not entry:
        return False
    if time.monotonic() - entry.get("ts", 0.0) > _INPUT_TTL_SECS:
        _CONNECT_INPUTS.pop(user_id, None)
        return False
    return True


def cancel_connect_input(user_id: int) -> bool:
    """Clear any pending /connect input prompt for *user_id*."""
    return _CONNECT_INPUTS.pop(user_id, None) is not None


def _start_prompt(user_id: int, action: str) -> tuple[TelegramScreen, InlineKeyboardMarkup]:
    _CONNECT_INPUTS[user_id] = {"action": action, "ts": time.monotonic()}
    title, guide, _ = _PROMPT_GUIDES[action]
    fallback = (
        f"🔌  <b>{htmlmod.escape(title.upper())}</b>\n"
        f"{LINE}\n\n"
        f"{guide}\n\n"
        f"<i>Send your reply now, or tap Cancel / run /cancel.</i>"
    )
    rich = (
        f"<h1>🔌 {htmlmod.escape(title)}</h1>"
        f"<p>{guide}</p>"
        "<footer>Reply in chat now, or tap Cancel below.</footer>"
    )
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("✕ Cancel Input", callback_data="conn:cancel_input")],
    ])
    return TelegramScreen(fallback, rich), markup


async def _probe_vidstream_api() -> dict[str, Any]:
    """Check VidStream API sidecar reachability via /health."""
    base = os.environ.get("VIDSTREAM_API_URL", "http://localhost:4030").rstrip("/")
    try:
        import aiohttp
        timeout = aiohttp.ClientTimeout(total=3, connect=2)
        t0 = time.perf_counter()
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.get(f"{base}/health") as resp:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                return {"ok": resp.status == 200, "status": resp.status, "url": base, "ms": ms}
    except Exception as e:
        return {"ok": False, "error": str(e)[:60], "url": base, "ms": 0.0}


def _safe_cid(val: Any) -> int | str | None:
    if val in (None, "", 0, "0"):
        return None
    s = str(val).strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return s


# ── Renderers ────────────────────────────────────────────────────────────


async def _render_connect_home(client: Client) -> tuple[TelegramScreen, InlineKeyboardMarkup]:
    from bot.database import db
    from bot.child_bots import child_bot_manager
    from bot.userbot import userbot_manager
    from bot.health import get_database_health
    from bot.source_config import get_default_source
    from bot.ai.config import ai_config
    from utils.proxy import mtproto_proxy, safe_mtproto_proxy_label

    db_health = await get_database_health()
    default_src = await get_default_source()

    main_ch = await db.get_main_channel() if db else None
    dump_ch = await db.get_dump_channel() if db else None
    fsub_ch = await db.get_fsub_channel() if db else None
    ongoing_ch = await db.get_ongoing_channel() if db else None
    gate_ch = await db.get_config("link_gate_channel") if db else None
    mapped_count = len(await db.list_channel_mappings()) if db else 0
    auto_ch = bool(await db.get_config("auto_channel_creation", False)) if db else False

    bots = await child_bot_manager.get_all_bots() if child_bot_manager else []
    online_bots = sum(1 for b in bots if b.get("is_online"))

    ub_status = userbot_manager.get_status() if userbot_manager else {"is_active": False}
    ub_online = bool(ub_status.get("is_active"))

    vs_res = await _probe_vidstream_api()
    from utils.cf_bypass import check_health as _cf_health
    cf_res = await _cf_health()
    mt_proxy = mtproto_proxy()
    proxy_label = safe_mtproto_proxy_label() or "Direct (no proxy)"

    db_badge = f"🟢 {db_health['latency_ms']}ms" if db_health.get("is_connected") else "🔴 Offline"
    vs_badge = f"🟢 {vs_res['ms']}ms" if vs_res.get("ok") else "🔴 Offline"
    if not cf_res.get("configured"):
        cf_badge = "⚪ No key (set CF_BYPASS_API_KEY)"
    elif cf_res.get("ok"):
        cf_badge = f"🟢 {cf_res['ms']}ms"
    else:
        cf_badge = f"🔴 HTTP {cf_res.get('status') or 'err'}"
    ub_badge = f"🟢 @{ub_status.get('username') or ub_status.get('name')}" if ub_online else "🔴 Disconnected"
    bots_badge = f"🟢 {online_bots}/{len(bots)} online" if bots else "⚪ None added"
    ai_badge = f"🟢 {ai_config.model}" if (ai_config.enabled and ai_config.api_key) else "⚪ Not configured"

    ch_ready = sum(1 for x in (main_ch, dump_ch, fsub_ch, ongoing_ch, gate_ch) if x)
    fallback = (
        f"🔌  <b>C O N N E C T   H U B</b>\n"
        f"{LINE}\n\n"
        f"<blockquote>Unified connection center for channels, worker bots, "
        f"userbot sessions, APIs &amp; streaming sources.</blockquote>\n\n"
        f"<b>▸ CHANNELS &amp; ROUTING</b>\n"
        f"{BULLET} Main: <code>{main_ch or 'Not set'}</code>\n"
        f"{BULLET} Dump: <code>{dump_ch or 'Not set'}</code>  {DOT}  FSub: <code>{fsub_ch or 'Off'}</code>\n"
        f"{BULLET} Gate: <code>{gate_ch or 'Off'}</code>  {DOT}  Ongoing: <code>{ongoing_ch or 'Off'}</code>\n"
        f"{BULLET} Mapped Series: <b>{mapped_count}</b>  {DOT}  Auto-Create: <b>{'ON' if auto_ch else 'OFF'}</b>\n\n"
        f"<b>▸ FLEET &amp; SESSIONS</b>\n"
        f"{BULLET} Worker Bots: {bots_badge}\n"
        f"{BULLET} Userbot: {ub_badge}\n\n"
        f"<b>▸ APIS &amp; CONNECTIVITY</b>\n"
        f"{BULLET} MongoDB: {db_badge}\n"
        f"{BULLET} VidStream API: {vs_badge}\n"
        f"{BULLET} CF-Bypass API: {cf_badge}\n"
        f"{BULLET} Default Source: <code>{htmlmod.escape(default_src)}</code>\n"
        f"{BULLET} AI Agent: {ai_badge}\n"
        f"{BULLET} Telegram Proxy: <code>{htmlmod.escape(proxy_label if mt_proxy else 'Direct')}</code>\n"
        f"{LINE}"
    )

    rich = (
        "<h1>🔌 Connect Hub</h1>"
        "<p>Manage every channel, worker bot, userbot session, API and source from one place.</p>"
        f"<blockquote><b>Channels configured:</b> {ch_ready}/5 {DOT} <b>Mapped series:</b> {mapped_count} {DOT} "
        f"<b>Workers:</b> {online_bots}/{len(bots)} {DOT} <b>MongoDB:</b> {db_badge}</blockquote>"
        "<details open><summary>▸ Channels &amp; Routing</summary><ul>"
        f"<li><b>Main:</b> <code>{main_ch or 'Not set'}</code></li>"
        f"<li><b>Dump:</b> <code>{dump_ch or 'Not set'}</code> {DOT} <b>FSub:</b> <code>{fsub_ch or 'Off'}</code></li>"
        f"<li><b>LinkGate:</b> <code>{gate_ch or 'Off'}</code> {DOT} <b>Ongoing:</b> <code>{ongoing_ch or 'Off'}</code></li>"
        f"<li><b>Auto-Channel:</b> {'ON' if auto_ch else 'OFF'} {DOT} <b>Mapped:</b> {mapped_count}</li>"
        "</ul></details>"
        "<details open><summary>▸ Fleet, APIs &amp; Sources</summary><ul>"
        f"<li><b>Worker Bots:</b> {bots_badge}</li>"
        f"<li><b>Userbot:</b> {ub_badge}</li>"
        f"<li><b>VidStream API:</b> {vs_badge}</li>"
        f"<li><b>CF-Bypass API:</b> {cf_badge}</li>"
        f"<li><b>Default Source:</b> <code>{htmlmod.escape(default_src)}</code></li>"
        f"<li><b>AI Assistant:</b> {ai_badge}</li>"
        f"<li><b>Proxy:</b> <code>{htmlmod.escape(proxy_label if mt_proxy else 'Direct')}</code></li>"
        "</ul></details>"
        "<footer>Choose a subsystem below to connect, test, or configure.</footer>"
    )

    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📡 Channels", callback_data="conn:channels"),
            InlineKeyboardButton("🤖 Worker Bots", callback_data="conn:bots"),
        ],
        [
            InlineKeyboardButton("👤 Userbot", callback_data="conn:userbot"),
            InlineKeyboardButton("🌐 APIs & Sources", callback_data="conn:apis"),
        ],
        [
            InlineKeyboardButton("🩺 Probe All Sources", callback_data="conn:probe_sources"),
            InlineKeyboardButton("↻ Refresh", callback_data="conn:home"),
        ],
        [
            InlineKeyboardButton("⚙ Settings", callback_data="open_settings"),
            InlineKeyboardButton("✕ Close", callback_data="settings_action:close"),
        ],
    ])
    return TelegramScreen(fallback, rich), markup


async def _render_channels_hub() -> tuple[TelegramScreen, InlineKeyboardMarkup]:
    from bot.database import db
    main_ch = await db.get_main_channel() if db else None
    dump_ch = await db.get_dump_channel() if db else None
    fsub_ch = await db.get_fsub_channel() if db else None
    fsub_mod = await db.get_fsub_mod() if db else True
    ongoing_ch = await db.get_ongoing_channel() if db else None
    gate_ch = await db.get_config("link_gate_channel") if db else None
    gate_mode = (await db.get_config("link_gate_mode", "request")) or "request" if db else "request"
    chan_link = await db.get_config("channel_invite_link") or await db.get_config("main_channel_link") if db else None
    auto_ch = bool(await db.get_config("auto_channel_creation", False)) if db else False
    album_mode = (await db.get_config("album_mode", "channel")) or "channel" if db else "channel"
    mapped = await db.list_channel_mappings() if db else []

    gate_label = f"{gate_ch} ({gate_mode})" if gate_ch else "Off"
    fsub_label = f"{fsub_ch} ({'2m timer' if fsub_mod else 'standard'})" if fsub_ch else "Off"

    fallback = (
        f"📡  <b>C H A N N E L   C O N N E C T I O N S</b>\n"
        f"{LINE}\n\n"
        f"{BULLET} <b>Main Channel:</b> <code>{main_ch or 'Not set'}</code>\n"
        f"{BULLET} <b>Dump Storage:</b> <code>{dump_ch or 'Not set'}</code>\n"
        f"{BULLET} <b>ForceSub:</b> <code>{htmlmod.escape(str(fsub_label))}</code>\n"
        f"{BULLET} <b>LinkGate:</b> <code>{htmlmod.escape(str(gate_label))}</code>\n"
        f"{BULLET} <b>Ongoing Alerts:</b> <code>{ongoing_ch or 'Not set'}</code>\n"
        f"{BULLET} <b>Invite Link:</b> <code>{htmlmod.escape(str(chan_link or 'Not set'))}</code>\n"
        f"{BULLET} <b>Auto-Create Channels:</b> <code>{'ON' if auto_ch else 'OFF'}</code>\n"
        f"{BULLET} <b>Album Mode:</b> <code>{htmlmod.escape(str(album_mode))}</code>\n"
        f"{BULLET} <b>Mapped Series Channels:</b> <b>{len(mapped)}</b>\n"
        f"{LINE}"
    )
    rich = (
        "<h1>📡 Channel Connections</h1>"
        "<ul>"
        f"<li><b>Main:</b> <code>{main_ch or 'Not set'}</code></li>"
        f"<li><b>Dump:</b> <code>{dump_ch or 'Not set'}</code></li>"
        f"<li><b>ForceSub:</b> <code>{htmlmod.escape(str(fsub_label))}</code></li>"
        f"<li><b>LinkGate:</b> <code>{htmlmod.escape(str(gate_label))}</code></li>"
        f"<li><b>Ongoing:</b> <code>{ongoing_ch or 'Not set'}</code></li>"
        f"<li><b>Invite Link:</b> <code>{htmlmod.escape(str(chan_link or 'Not set'))}</code></li>"
        f"<li><b>Auto-Create:</b> {'ON' if auto_ch else 'OFF'} {DOT} <b>Album Mode:</b> <code>{htmlmod.escape(str(album_mode))}</code></li>"
        f"<li><b>Mapped Channels:</b> {len(mapped)}</li>"
        "</ul>"
        "<footer>Tap a button to update a channel or toggle routing.</footer>"
    )
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📥 Set Dump", callback_data="conn:prompt:dump"),
            InlineKeyboardButton("🔒 Set FSub", callback_data="conn:prompt:fsub"),
        ],
        [
            InlineKeyboardButton("🚪 Set LinkGate", callback_data="conn:prompt:linkgate"),
            InlineKeyboardButton("📡 Set Ongoing", callback_data="conn:prompt:ongoing"),
        ],
        [
            InlineKeyboardButton("🔗 Channel Link", callback_data="conn:prompt:channellink"),
            InlineKeyboardButton("📺 Map Series", callback_data="conn:prompt:mapchannel"),
        ],
        [
            InlineKeyboardButton(f"⚙ Auto-Ch: {'ON' if auto_ch else 'OFF'}", callback_data="conn:toggle_autochannel"),
            InlineKeyboardButton(f"🗂 Album: {album_mode}", callback_data="conn:cycle_albummode"),
        ],
        [
            InlineKeyboardButton(f"🚪 Gate Mode: {gate_mode if gate_ch else 'off'}", callback_data="conn:cycle_linkgate"),
            InlineKeyboardButton(f"📋 Mapped ({len(mapped)})", callback_data="conn:mapped:1"),
        ],
        [
            InlineKeyboardButton("◂ Back", callback_data="conn:home"),
            InlineKeyboardButton("✕ Close", callback_data="settings_action:close"),
        ],
    ])
    return TelegramScreen(fallback, rich), markup


async def _render_mapped_channels(page: int = 1) -> tuple[TelegramScreen, InlineKeyboardMarkup]:
    from bot.database import db
    channels = await db.list_channel_mappings() if db else []
    per_page = 6
    total_pages = max(1, (len(channels) + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    slice_items = channels[(page - 1) * per_page : page * per_page]

    lines = [f"📺  <b>M A P P E D   C H A N N E L S</b>  {DOT}  Page {page}/{total_pages}\n{LINE}\n"]
    rich_items = []
    if not slice_items:
        lines.append("<i>No series channels mapped yet. Use Map Series or /mapchannel.</i>")
    else:
        for ch in slice_items:
            slug = ch.get("series_slug", "?")
            title = ch.get("series_title", slug)
            cid = ch.get("channel_id", "?")
            lang = ch.get("language") or "Default"
            audio = ch.get("audio") or "Auto"
            lines.append(
                f"{BULLET} <b>{htmlmod.escape(str(title))}</b>\n"
                f"   <code>{htmlmod.escape(str(slug))}</code> {DOT} ID <code>{cid}</code> {DOT} {htmlmod.escape(str(lang))}/{htmlmod.escape(str(audio))}"
            )
            rich_items.append(
                f"<li><b>{htmlmod.escape(str(title))}</b> — <code>{htmlmod.escape(str(slug))}</code> "
                f"({cid}, {htmlmod.escape(str(lang))}/{htmlmod.escape(str(audio))})</li>"
            )

    rich = (
        f"<h1>📺 Mapped Channels ({len(channels)})</h1>"
        f"<p>Page {page} of {total_pages}</p>"
        + (f"<ul>{''.join(rich_items)}</ul>" if rich_items else "<p>No mapped channels yet.</p>")
        + "<footer>Use Map Series to add or update a series channel.</footer>"
    )
    buttons: list[list[InlineKeyboardButton]] = []
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◂ Prev", callback_data=f"conn:mapped:{page - 1}"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("Next ▸", callback_data=f"conn:mapped:{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([
        InlineKeyboardButton("📺 Map Series", callback_data="conn:prompt:mapchannel"),
        InlineKeyboardButton("◂ Channels", callback_data="conn:channels"),
    ])
    return TelegramScreen("\n".join(lines), rich), InlineKeyboardMarkup(buttons)


async def _render_bots_hub(client: Client) -> tuple[TelegramScreen, InlineKeyboardMarkup]:
    from bot.child_bots import child_bot_manager
    main_me = await client.get_me()
    bots = await child_bot_manager.get_all_bots() if child_bot_manager else []

    lines = [
        f"🤖  <b>W O R K E R   B O T S</b>\n{LINE}\n",
        f"{BULLET} <b>Main Bot:</b> @{htmlmod.escape(main_me.username or 'bot')}\n",
    ]
    rich_items = []
    buttons: list[list[InlineKeyboardButton]] = []

    if not bots:
        lines.append("<i>No child worker bots connected. Tap Connect Bot Token to add one.</i>")
    else:
        for b in bots:
            uname = b.get("username", "Unknown")
            bid = b.get("bot_id")
            q = (b.get("quality") or "all").upper()
            online = "🟢" if b.get("is_online") else "🔴"
            served = b.get("files_served", 0)
            lines.append(f"{BULLET} {online} <b>@{htmlmod.escape(str(uname))}</b> {DOT} <code>{q}</code> {DOT} {served} files")
            rich_items.append(
                f"<li>{online} <b>@{htmlmod.escape(str(uname))}</b> — Tier <code>{q}</code> {DOT} {served} delivered</li>"
            )
            buttons.append([
                InlineKeyboardButton(f"⚡ @{uname} [{q}]", callback_data=f"conn:bot_q:{bid}"),
                InlineKeyboardButton("🗑 Remove", callback_data=f"conn:bot_del:{bid}"),
            ])

    rich = (
        "<h1>🤖 Worker Bots</h1>"
        f"<p><b>Main Controller:</b> @{htmlmod.escape(main_me.username or 'bot')}</p>"
        + (f"<ul>{''.join(rich_items)}</ul>" if rich_items else "<p>No child worker bots connected yet.</p>")
        + "<footer>Tap a bot tier to cycle 480p / 720p / 1080p / 4K / ALL.</footer>"
    )
    buttons.append([
        InlineKeyboardButton("➕ Connect Bot Token", callback_data="conn:prompt:addbot"),
        InlineKeyboardButton("🔄 Refresh Albums", callback_data="conn:refresh_albums"),
    ])
    buttons.append([
        InlineKeyboardButton("◂ Back", callback_data="conn:home"),
        InlineKeyboardButton("✕ Close", callback_data="settings_action:close"),
    ])
    return TelegramScreen("\n".join(lines), rich), InlineKeyboardMarkup(buttons)


async def _render_userbot_hub() -> tuple[TelegramScreen, InlineKeyboardMarkup]:
    from bot.userbot import userbot_manager
    from bot.database import db

    st = userbot_manager.get_status() if userbot_manager else {"is_active": False}
    active = bool(st.get("is_active"))
    auto_ch = bool(await db.get_config("auto_channel_creation", False)) if db else False
    album_mode = (await db.get_config("album_mode", "channel")) or "channel" if db else "channel"

    if active:
        who = f"{st.get('name', 'User')} (@{st.get('username') or 'none'}, <code>{st.get('user_id')}</code>)"
        state_line = f"🟢 <b>Connected</b> — {who}"
    else:
        state_line = "🔴 <b>Disconnected</b> — connect via phone OTP or string session."

    fallback = (
        f"👤  <b>U S E R B O T   S E S S I O N</b>\n"
        f"{LINE}\n\n"
        f"{state_line}\n\n"
        f"{BULLET} <b>Auto Channel Creation:</b> <code>{'ON' if auto_ch else 'OFF'}</code>\n"
        f"{BULLET} <b>Album Mode:</b> <code>{htmlmod.escape(str(album_mode))}</code>\n"
        f"{LINE}"
    )
    rich = (
        "<h1>👤 Userbot Session</h1>"
        f"<p>{state_line}</p>"
        f"<ul><li><b>Auto-Channel:</b> {'ON' if auto_ch else 'OFF'}</li>"
        f"<li><b>Album Mode:</b> <code>{htmlmod.escape(str(album_mode))}</code></li></ul>"
        "<footer>A connected userbot enables automatic dedicated anime channel creation.</footer>"
    )

    buttons: list[list[InlineKeyboardButton]] = []
    if active:
        buttons.append([
            InlineKeyboardButton("🩺 Check Latency", callback_data="conn:ub_ping"),
            InlineKeyboardButton("🔌 Disconnect", callback_data="conn:ub_logout"),
        ])
    else:
        buttons.append([
            InlineKeyboardButton("📱 Phone OTP Login", callback_data="conn:ub_login"),
            InlineKeyboardButton("🔑 String Session", callback_data="conn:prompt:session"),
        ])
    buttons.append([
        InlineKeyboardButton(f"⚙ Auto-Ch: {'ON' if auto_ch else 'OFF'}", callback_data="conn:toggle_autochannel_ub"),
        InlineKeyboardButton("◂ Back", callback_data="conn:home"),
    ])
    return TelegramScreen(fallback, rich), InlineKeyboardMarkup(buttons)


async def _render_apis_hub() -> tuple[TelegramScreen, InlineKeyboardMarkup]:
    from bot.health import get_database_health
    from bot.source_config import get_default_source
    from bot.ai.config import ai_config
    from config.settings import settings
    from utils.proxy import mtproto_proxy, safe_mtproto_proxy_label

    from utils.cf_bypass import check_health as _cf_health
    db_h, vs_h, cf_h, default_src = await asyncio.gather(
        get_database_health(),
        _probe_vidstream_api(),
        _cf_health(),
        get_default_source(),
    )
    try:
        from config import Config
        tmdb_key = getattr(Config, "TMDB_API_KEY", "") or ""
    except Exception:
        tmdb_key = ""
    tmdb_ok = bool(tmdb_key or os.environ.get("TMDB_API_KEY"))
    ai_ok = bool(ai_config.enabled and ai_config.api_key)
    mt_proxy = mtproto_proxy()
    proxy_str = safe_mtproto_proxy_label() if mt_proxy else "Direct (no proxy)"

    db_s = f"🟢 Connected ({db_h['latency_ms']}ms)" if db_h.get("is_connected") else f"🔴 {db_h.get('error', 'Offline')}"
    vs_s = f"🟢 Online ({vs_h['ms']}ms)" if vs_h.get("ok") else f"🔴 Offline ({vs_h.get('url')})"
    if not cf_h.get("configured"):
        cf_s = f"🟡 Key not set in .env ({cf_h.get('url')})"
    elif cf_h.get("ok"):
        cf_s = f"🟢 Authenticated ({cf_h['ms']}ms)"
    else:
        cf_s = f"🔴 HTTP {cf_h.get('status') or cf_h.get('error', 'Offline')}"
    tmdb_s = "🟢 Configured" if tmdb_ok else "⚪ Not set (AniList/Kitsu active)"
    ai_s = f"🟢 {ai_config.name} ({ai_config.model})" if ai_ok else "⚪ Disabled / no key"

    fallback = (
        f"🌐  <b>A P I S   &amp;   C O N N E C T I V I T Y</b>\n"
        f"{LINE}\n\n"
        f"{BULLET} <b>MongoDB:</b> {db_s}\n"
        f"{BULLET} <b>VidStream API:</b> {vs_s}\n"
        f"{BULLET} <b>CF-Bypass API:</b> {htmlmod.escape(cf_s)}\n"
        f"{BULLET} <b>TMDB Posters:</b> {tmdb_s}\n"
        f"{BULLET} <b>AI Assistant:</b> {htmlmod.escape(ai_s)}\n"
        f"{BULLET} <b>Telegram Proxy:</b> <code>{htmlmod.escape(proxy_str)}</code>\n"
        f"{BULLET} <b>Default Source:</b> <code>{htmlmod.escape(default_src)}</code>\n"
        f"{LINE}"
    )
    rich = (
        "<h1>🌐 APIs &amp; Connectivity</h1>"
        "<ul>"
        f"<li><b>MongoDB:</b> {db_s}</li>"
        f"<li><b>VidStream API:</b> {vs_s}</li>"
        f"<li><b>CF-Bypass API:</b> {htmlmod.escape(cf_s)}</li>"
        f"<li><b>TMDB Posters:</b> {tmdb_s}</li>"
        f"<li><b>AI Assistant:</b> {htmlmod.escape(ai_s)}</li>"
        f"<li><b>Telegram Proxy:</b> <code>{htmlmod.escape(proxy_str)}</code></li>"
        f"<li><b>Default Source:</b> <code>{htmlmod.escape(default_src)}</code></li>"
        "</ul>"
        "<footer>Probe all 10 streaming sources or switch the active default source below.</footer>"
    )
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🌐 Probe All 10 Sources", callback_data="conn:probe_sources"),
            InlineKeyboardButton(f"🎬 Source: {default_src}", callback_data="conn:sources:1"),
        ],
        [
            InlineKeyboardButton(f"🤖 AI: {'ON' if ai_config.enabled else 'OFF'}", callback_data="conn:toggle_ai"),
            InlineKeyboardButton("↻ Re-test", callback_data="conn:apis"),
        ],
        [
            InlineKeyboardButton("◂ Back", callback_data="conn:home"),
            InlineKeyboardButton("✕ Close", callback_data="settings_action:close"),
        ],
    ])
    return TelegramScreen(fallback, rich), markup


async def _render_sources_probe() -> tuple[TelegramScreen, InlineKeyboardMarkup]:
    from extractors.multisource import multi_source_manager
    from bot.source_config import get_default_source

    statuses, default_src = await asyncio.gather(
        multi_source_manager.probe_sources_status(),
        get_default_source(),
    )
    alive_count = sum(1 for s in statuses if s.get("alive"))
    lines = [f"🌐  <b>S O U R C E   H E A L T H</b>  {DOT}  {alive_count}/{len(statuses)} Online\n{LINE}\n"]
    rich_items = []
    for st in statuses:
        name = st["name"]
        tag = " ★" if name == default_src else ""
        icon = "🔴 Benched" if st.get("benched") else ("🟢" if st.get("alive") else "🟡 Unreachable")
        origin = st.get("origin") or "—"
        lines.append(f"{BULLET} {icon} <b>{htmlmod.escape(name)}{tag}</b> — <code>{htmlmod.escape(origin)}</code>")
        rich_items.append(
            f"<li>{icon} <b>{htmlmod.escape(name)}{tag}</b> — <code>{htmlmod.escape(origin)}</code></li>"
        )
    lines.append(f"\n<i>★ = Default search &amp; download lead</i>")

    rich = (
        f"<h1>🌐 Live Source Health ({alive_count}/{len(statuses)})</h1>"
        f"<ul>{''.join(rich_items)}</ul>"
        "<footer>★ marks your active default source.</footer>"
    )
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🎬 Switch Default Source", callback_data="conn:sources:1"),
            InlineKeyboardButton("↻ Re-probe", callback_data="conn:probe_sources"),
        ],
        [
            InlineKeyboardButton("◂ APIs", callback_data="conn:apis"),
            InlineKeyboardButton("⌂ Connect Home", callback_data="conn:home"),
        ],
    ])
    return TelegramScreen("\n".join(lines), rich), markup


async def _render_source_selector() -> tuple[TelegramScreen, InlineKeyboardMarkup]:
    from bot.source_config import SOURCE_CATALOG, get_default_source
    current = await get_default_source()
    lines = [
        f"🎬  <b>D E F A U L T   S O U R C E</b>\n{LINE}\n",
        f"Active lead: <b>{htmlmod.escape(current)}</b>\n",
        "<i>Tap any source below to promote it immediately:</i>\n",
    ]
    rich_items = []
    buttons: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for name, desc in SOURCE_CATALOG:
        mark = "● " if name == current else ""
        lines.append(f"{BULLET} <b>{htmlmod.escape(name)}</b> — {htmlmod.escape(desc)}")
        rich_items.append(f"<li><b>{htmlmod.escape(name)}</b> — {htmlmod.escape(desc)}</li>")
        row.append(InlineKeyboardButton(f"{mark}{name}", callback_data=f"conn:setsrc:{name}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([
        InlineKeyboardButton("🌐 Live Probe", callback_data="conn:probe_sources"),
        InlineKeyboardButton("◂ Back", callback_data="conn:home"),
    ])
    rich = (
        "<h1>🎬 Default Source</h1>"
        f"<p>Active lead: <b>{htmlmod.escape(current)}</b></p>"
        f"<details><summary>All {len(SOURCE_CATALOG)} sources</summary><ul>{''.join(rich_items)}</ul></details>"
        "<footer>Tap a source button below to switch immediately.</footer>"
    )
    return TelegramScreen("\n".join(lines), rich), InlineKeyboardMarkup(buttons)


# ── Command & Input Handlers ─────────────────────────────────────────────


@require_owner
async def cmd_connect(client: Client, message: Message):
    """Open the unified /connect hub."""
    screen, markup = await _render_connect_home(client)
    await reply_screen(message, screen, reply_markup=markup)


async def handle_connect_input(client: Client, message: Message) -> bool:
    """Process a guided text reply for a pending /connect prompt. Returns True if consumed."""
    user = message.from_user
    if not user or not is_owner(user.id):
        return False
    entry = _CONNECT_INPUTS.get(user.id)
    if not entry:
        return False
    if time.monotonic() - entry.get("ts", 0.0) > _INPUT_TTL_SECS:
        _CONNECT_INPUTS.pop(user.id, None)
        return False

    action = entry["action"]
    raw = (message.text or "").strip()
    _, _, is_secret = _PROMPT_GUIDES.get(action, ("", "", False))
    if is_secret:
        try:
            await message.delete()
        except Exception:
            pass

    if raw.lower() in ("/cancel", "cancel"):
        _CONNECT_INPUTS.pop(user.id, None)
        await message.reply_text("❌ Connection setup cancelled.")
        return True

    from bot.database import db
    _CONNECT_INPUTS.pop(user.id, None)

    try:
        if action == "dump":
            if not db:
                raise RuntimeError("Database not connected")
            if raw.lower() == "off":
                await db.set_dump_channel(None)
                msg = "✅ Dump storage channel cleared."
            else:
                cid = _safe_cid(raw)
                if not isinstance(cid, int):
                    raise ValueError("Provide a numeric channel ID starting with -100.")
                await db.set_dump_channel(cid)
                msg = f"✅ Dump channel connected: <code>{cid}</code>"

        elif action == "fsub":
            if not db:
                raise RuntimeError("Database not connected")
            if raw.lower() == "off":
                await db.set_fsub_channel(None)
                msg = "✅ ForceSub disabled."
            else:
                cid = _safe_cid(raw)
                await db.set_fsub_channel(cid)
                msg = f"✅ ForceSub channel connected: <code>{htmlmod.escape(str(cid))}</code>"

        elif action == "ongoing":
            if not db:
                raise RuntimeError("Database not connected")
            if raw.lower() == "off":
                await db.set_ongoing_channel(None)
                msg = "✅ Ongoing notification channel cleared."
            else:
                cid = _safe_cid(raw)
                if not isinstance(cid, int):
                    raise ValueError("Provide a numeric channel ID starting with -100.")
                await db.set_ongoing_channel(cid)
                msg = f"✅ Ongoing notification channel connected: <code>{cid}</code>"

        elif action == "channellink":
            if not db:
                raise RuntimeError("Database not connected")
            if not raw.startswith(("http://", "https://")):
                raise ValueError("Provide a valid https://t.me/... invite URL.")
            await db.set_config("channel_invite_link", raw)
            await db.set_config("main_channel_link", raw)
            msg = f"✅ Main channel invite link updated:\n<code>{htmlmod.escape(raw)}</code>"

        elif action == "linkgate":
            if not db:
                raise RuntimeError("Database not connected")
            from bot.linkgate import CHANNEL_KEY, MODE_KEY, MODES
            parts = raw.split()
            if parts[0].lower() == "off":
                await db.set_config(CHANNEL_KEY, None)
                msg = "✅ LinkGate disabled."
            else:
                cid = _safe_cid(parts[0])
                mode = parts[1].lower() if len(parts) > 1 and parts[1].lower() in MODES else "request"
                await db.set_config(CHANNEL_KEY, cid)
                await db.set_config(MODE_KEY, mode)
                msg = f"✅ LinkGate connected: <code>{htmlmod.escape(str(cid))}</code> (mode: <code>{mode}</code>)"

        elif action == "mapchannel":
            if not db:
                raise RuntimeError("Database not connected")
            parts = raw.split(maxsplit=2)
            if len(parts) < 2:
                raise ValueError("Format: &lt;series-slug&gt; &lt;channel_id&gt; [invite_link]")
            slug = parts[0].strip()
            cid = _safe_cid(parts[1])
            if not isinstance(cid, int):
                raise ValueError("Channel ID must be numeric (e.g. -1001234567890).")
            link = parts[2].strip() if len(parts) > 2 else ""
            await db.set_channel_mapping(slug, cid, invite_link=link)
            msg = f"✅ Mapped <code>{htmlmod.escape(slug)}</code> → <code>{cid}</code>"

        elif action == "addbot":
            from bot.child_bots import child_bot_manager
            if not child_bot_manager:
                raise RuntimeError("Child bot manager is not initialized")
            parts = raw.split()
            token = parts[0].strip()
            quality = parts[1].strip().lower() if len(parts) > 1 else "all"
            res = await child_bot_manager.add_bot(token, quality=quality)
            msg = (
                f"✅ <b>Child Worker Bot Connected!</b>\n"
                f"🤖 @{res['username']} (<code>{res['bot_id']}</code>) · Tier: <code>{res['quality'].upper()}</code>"
            )

        elif action == "session":
            from bot.userbot import userbot_manager
            if not userbot_manager:
                raise RuntimeError("Userbot manager is not initialized")
            msg = await userbot_manager.login_with_session(raw)

        else:
            msg = "⚠️ Unknown setup action."

    except Exception as e:
        msg = f"❌ <b>Connection update failed:</b> {htmlmod.escape(str(e))}"

    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔌 Back to /connect Hub", callback_data="conn:home")],
    ])
    await message.reply_text(msg, parse_mode=enums.ParseMode.HTML, reply_markup=markup)
    return True


async def connect_callback(client: Client, query: CallbackQuery):
    """Handle all conn:* callbacks from /connect Hub."""
    user = query.from_user
    if not user or not is_owner(user.id):
        await query.answer("⛔ Owner only.", show_alert=True)
        return

    data = query.data or ""
    from bot.database import db

    if data == "conn:cancel_input":
        cancel_connect_input(user.id)
        screen, markup = await _render_connect_home(client)
        await edit_screen(query, screen, reply_markup=markup)
        await query.answer("Cancelled")
        return

    if data == "conn:home":
        screen, markup = await _render_connect_home(client)
        await edit_screen(query, screen, reply_markup=markup)
        await query.answer()
        return

    if data == "conn:channels":
        screen, markup = await _render_channels_hub()
        await edit_screen(query, screen, reply_markup=markup)
        await query.answer()
        return

    if data.startswith("conn:mapped:"):
        try:
            page = int(data.split(":")[2])
        except Exception:
            page = 1
        screen, markup = await _render_mapped_channels(page)
        await edit_screen(query, screen, reply_markup=markup)
        await query.answer()
        return

    if data == "conn:bots":
        screen, markup = await _render_bots_hub(client)
        await edit_screen(query, screen, reply_markup=markup)
        await query.answer()
        return

    if data == "conn:userbot":
        screen, markup = await _render_userbot_hub()
        await edit_screen(query, screen, reply_markup=markup)
        await query.answer()
        return

    if data == "conn:apis":
        screen, markup = await _render_apis_hub()
        await edit_screen(query, screen, reply_markup=markup)
        await query.answer()
        return

    if data == "conn:probe_sources":
        await query.answer("Probing all 10 sources…")
        screen, markup = await _render_sources_probe()
        await edit_screen(query, screen, reply_markup=markup)
        return

    if data.startswith("conn:sources:"):
        screen, markup = await _render_source_selector()
        await edit_screen(query, screen, reply_markup=markup)
        await query.answer()
        return

    if data.startswith("conn:setsrc:"):
        src_name = data.split(":", 2)[2]
        from bot.source_config import set_default_source
        try:
            chosen = await set_default_source(src_name)
            await query.answer(f"Default source: {chosen}")
        except Exception as e:
            await query.answer(f"Failed: {e}", show_alert=True)
            return
        screen, markup = await _render_source_selector()
        await edit_screen(query, screen, reply_markup=markup)
        return

    if data.startswith("conn:prompt:"):
        action = data.split(":", 2)[2]
        if action not in _PROMPT_GUIDES:
            await query.answer("Unknown prompt", show_alert=True)
            return
        screen, markup = _start_prompt(user.id, action)
        await edit_screen(query, screen, reply_markup=markup)
        await query.answer("Reply in chat")
        return

    if data in ("conn:toggle_autochannel", "conn:toggle_autochannel_ub"):
        if db:
            cur = bool(await db.get_config("auto_channel_creation", False))
            await db.set_config("auto_channel_creation", not cur)
            await query.answer(f"Auto-Channel: {'ON' if not cur else 'OFF'}")
        if data.endswith("_ub"):
            screen, markup = await _render_userbot_hub()
        else:
            screen, markup = await _render_channels_hub()
        await edit_screen(query, screen, reply_markup=markup)
        return

    if data == "conn:cycle_albummode":
        if db:
            modes = ("channel", "both", "direct")
            cur = await db.get_config("album_mode", "channel")
            nxt = modes[(modes.index(cur) + 1) % len(modes)] if cur in modes else "channel"
            await db.set_config("album_mode", nxt)
            await query.answer(f"Album mode: {nxt}")
        screen, markup = await _render_channels_hub()
        await edit_screen(query, screen, reply_markup=markup)
        return

    if data == "conn:cycle_linkgate":
        if db:
            from bot.linkgate import CHANNEL_KEY, MODE_KEY, MODES
            ch = await db.get_config(CHANNEL_KEY)
            if not ch:
                await query.answer("Set a LinkGate channel first.", show_alert=True)
                return
            cur = await db.get_config(MODE_KEY, "request")
            nxt = MODES[(MODES.index(cur) + 1) % len(MODES)] if cur in MODES else "request"
            await db.set_config(MODE_KEY, nxt)
            await query.answer(f"LinkGate mode: {nxt}")
        screen, markup = await _render_channels_hub()
        await edit_screen(query, screen, reply_markup=markup)
        return

    if data.startswith("conn:bot_q:"):
        bid = data.split(":", 2)[2]
        from bot.child_bots import child_bot_manager
        if child_bot_manager:
            bots = await child_bot_manager.get_all_bots()
            cur_q = "all"
            for b in bots:
                if str(b.get("bot_id")) == str(bid):
                    cur_q = str(b.get("quality", "all")).lower()
                    break
            nxt_q = _QUALITY_CYCLE[(_QUALITY_CYCLE.index(cur_q) + 1) % len(_QUALITY_CYCLE)] if cur_q in _QUALITY_CYCLE else "all"
            await child_bot_manager.set_bot_quality(bid, nxt_q)
            await query.answer(f"Bot tier → {nxt_q.upper()}")
        screen, markup = await _render_bots_hub(client)
        await edit_screen(query, screen, reply_markup=markup)
        return

    if data.startswith("conn:bot_del:"):
        bid = data.split(":", 2)[2]
        from bot.child_bots import child_bot_manager
        if child_bot_manager:
            ok = await child_bot_manager.remove_bot(bid)
            await query.answer("Worker bot removed" if ok else "Bot not found")
        screen, markup = await _render_bots_hub(client)
        await edit_screen(query, screen, reply_markup=markup)
        return

    if data == "conn:refresh_albums":
        from bot.library import library_manager
        if not library_manager:
            await query.answer("Library manager unavailable", show_alert=True)
            return
        await query.answer("Refreshing albums…")
        try:
            count = await library_manager.refresh_all_albums()
            await query.answer(f"Refreshed {count} album(s)", show_alert=True)
        except Exception as e:
            await query.answer(f"Failed: {e}", show_alert=True)
        return

    if data == "conn:ub_login":
        from bot.userbot import userbot_manager
        if not userbot_manager:
            await query.answer("Userbot manager unavailable", show_alert=True)
            return
        prompt_text = await userbot_manager.start_interactive_login(user.id)
        await query.message.reply_text(prompt_text, parse_mode=enums.ParseMode.HTML)
        await query.answer("Check chat for login steps")
        return

    if data == "conn:ub_logout":
        from bot.userbot import userbot_manager
        if userbot_manager:
            await userbot_manager.logout()
            await query.answer("Userbot disconnected")
        screen, markup = await _render_userbot_hub()
        await edit_screen(query, screen, reply_markup=markup)
        return

    if data == "conn:ub_ping":
        from bot.userbot import userbot_manager
        if userbot_manager:
            res = await userbot_manager.check_health()
            if res.get("is_connected"):
                await query.answer(f"Userbot OK · {res.get('latency_ms', '?')}ms", show_alert=True)
            else:
                await query.answer(f"Disconnected: {res.get('error', '?')}", show_alert=True)
        return

    if data == "conn:toggle_ai":
        from bot.ai.config import ai_config
        ai_config.enabled = not ai_config.enabled
        await query.answer(f"AI Assistant: {'ON' if ai_config.enabled else 'OFF'}")
        screen, markup = await _render_apis_hub()
        await edit_screen(query, screen, reply_markup=markup)
        return

    await query.answer()
