"""Interactive Anime Schedule Handlers (/schedule) with Today, Weekly & Upcoming views."""

from __future__ import annotations
import html
import logging
import math
import re
from datetime import datetime, timezone, timedelta

from bot.telegram import Client, enums, filters
from bot.telegram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from bot.emojis import BULLET, DOT, LINE
from bot.schedule import schedule_service, DAY_NAMES
from bot.ui import TelegramScreen, edit_screen

log = logging.getLogger(__name__)

ITEMS_PER_PAGE = 5


def _build_schedule_menu_markup(
    current_mode: str,
    page: int,
    total_pages: int,
    selected_day: int | None = None,
) -> InlineKeyboardMarkup:
    """Build classic navigation keyboard for schedule views."""
    keyboard: list[list[InlineKeyboardButton]] = []

    # Mode Selector
    mode_buttons = [
        InlineKeyboardButton(f"{'• ' if current_mode == 'today' else ''}📌 Today", callback_data="sch:today:1"),
        InlineKeyboardButton(f"{'• ' if current_mode == 'week' else ''}📆 Weekly", callback_data=f"sch:week:{selected_day or 0}:1"),
        InlineKeyboardButton(f"{'• ' if current_mode == 'upcoming' else ''}🔜 Upcoming", callback_data="sch:upcoming:1"),
    ]
    keyboard.append(mode_buttons)

    # Weekly day selector if in weekly mode
    if current_mode == "week":
        day_row_1 = []
        day_row_2 = []
        for i in range(4):  # Mon-Thu
            d_name = DAY_NAMES[i][:3]
            mark = "● " if selected_day == i else ""
            day_row_1.append(InlineKeyboardButton(f"{mark}{d_name}", callback_data=f"sch:week:{i}:1"))
        for i in range(4, 7):  # Fri-Sun
            d_name = DAY_NAMES[i][:3]
            mark = "● " if selected_day == i else ""
            day_row_2.append(InlineKeyboardButton(f"{mark}{d_name}", callback_data=f"sch:week:{i}:1"))
        keyboard.append(day_row_1)
        keyboard.append(day_row_2)

    # Pagination row
    nav_row = []
    if page > 1:
        cb = f"sch:{current_mode}:{selected_day}:{page-1}" if current_mode == "week" else f"sch:{current_mode}:{page-1}"
        nav_row.append(InlineKeyboardButton("◀ Prev", callback_data=cb))

    nav_row.append(InlineKeyboardButton(f"Page {page}/{max(1, total_pages)}", callback_data="sch:noop"))

    if page < total_pages:
        cb = f"sch:{current_mode}:{selected_day}:{page+1}" if current_mode == "week" else f"sch:{current_mode}:{page+1}"
        nav_row.append(InlineKeyboardButton("Next ▶", callback_data=cb))

    keyboard.append(nav_row)
    return InlineKeyboardMarkup(keyboard)


def _build_modern_schedule_markup(
    current_mode: str,
    page: int,
    total_pages: int,
    selected_day: int | None = None,
) -> InlineKeyboardMarkup:
    """Build dark-cinematic schedule navigation with Today / Weekly / Upcoming & pagination."""
    keyboard: list[list[InlineKeyboardButton]] = []

    keyboard.append([
        InlineKeyboardButton(
            f"{'● ' if current_mode == 'today' else ''}📅 Today",
            callback_data="sch:today:1",
        ),
        InlineKeyboardButton(
            f"{'● ' if current_mode == 'week' else ''}📆 Weekly",
            callback_data=f"sch:week:{selected_day if selected_day is not None else 0}:1",
        ),
        InlineKeyboardButton(
            f"{'● ' if current_mode == 'upcoming' else ''}🔜 Upcoming",
            callback_data="sch:upcoming:1",
        ),
    ])

    if current_mode == "week":
        row_a = [
            InlineKeyboardButton(
                f"{'● ' if selected_day == i else ''}{DAY_NAMES[i][:3]}",
                callback_data=f"sch:week:{i}:1",
            )
            for i in range(4)
        ]
        row_b = [
            InlineKeyboardButton(
                f"{'● ' if selected_day == i else ''}{DAY_NAMES[i][:3]}",
                callback_data=f"sch:week:{i}:1",
            )
            for i in range(4, 7)
        ]
        keyboard.append(row_a)
        keyboard.append(row_b)

    if total_pages > 1:
        nav_row = []
        if page > 1:
            cb = f"sch:{current_mode}:{selected_day}:{page-1}" if current_mode == "week" else f"sch:{current_mode}:{page-1}"
            nav_row.append(InlineKeyboardButton("◂ Prev", callback_data=cb))
        nav_row.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="sch:noop"))
        if page < total_pages:
            cb = f"sch:{current_mode}:{selected_day}:{page+1}" if current_mode == "week" else f"sch:{current_mode}:{page+1}"
            nav_row.append(InlineKeyboardButton("Next ▸", callback_data=cb))
        keyboard.append(nav_row)

    refresh_cb = f"sch:{current_mode}:{selected_day}:{page}" if current_mode == "week" else f"sch:{current_mode}:{page}"
    keyboard.append([
        InlineKeyboardButton("↻ Refresh", callback_data=refresh_cb),
        InlineKeyboardButton("⌂ Menu", callback_data="m:main"),
        InlineKeyboardButton("✕ Close", callback_data="sch:close"),
    ])

    return InlineKeyboardMarkup(keyboard)


def _format_schedule_text(
    schedules: list[dict],
    mode: str,
    page: int,
    selected_day: int | None = None,
) -> tuple[str, int]:
    """Format classic schedule page text."""
    if not schedules:
        header = f"📅 <b>Anime Airing Schedule</b>\n\nℹ️ <i>No scheduled releases found for this timeframe.</i>"
        return header, 1

    total_items = len(schedules)
    total_pages = max(1, math.ceil(total_items / ITEMS_PER_PAGE))
    page = max(1, min(page, total_pages))

    start_idx = (page - 1) * ITEMS_PER_PAGE
    end_idx = start_idx + ITEMS_PER_PAGE
    page_items = schedules[start_idx:end_idx]

    if mode == "today":
        title_mode = "Today's Releases 📌"
    elif mode == "week":
        day_str = DAY_NAMES[selected_day] if selected_day is not None and 0 <= selected_day < 7 else "This Week"
        title_mode = f"Weekly Schedule — {day_str} 📆"
    else:
        title_mode = "Upcoming Anime (Next 48 Hours) 🔜"

    lines = [
        f"📅 <b>Anime Airing Schedule</b> — <i>{title_mode}</i>",
        "──────────────────────────",
    ]

    for idx, s in enumerate(page_items, start=start_idx + 1):
        if s.get("source") == "animedubhindi":
            anime_title = html.escape(s.get("title", "Unknown Anime"))
            season_str = s.get("season", "Season 1")
            ep = s.get("episode", 1)
            day_str = s.get("day", "Today")
            time_str = s.get("time", "")
            audio_str = s.get("audio", "Hindi Dub")
            lines.append(
                f"<b>{idx}. {anime_title}</b>\n"
                f"   ├ 🎬 <b>Episode:</b> <code>{season_str} EP {ep}</code>\n"
                f"   ├ ⏰ <b>Day:</b> <code>{day_str}</code>\n"
                f"   ├ 🕐 <b>Time:</b> <code>{time_str} IST</code>\n"
                f"   └ 🏷 <b>Audio:</b> 🇮🇳 {audio_str}"
            )
        else:
            media = s.get("media", {})
            title_dict = media.get("title", {})
            anime_title = title_dict.get("english") or title_dict.get("romaji") or "Unknown Anime"
            anime_title = html.escape(anime_title)
            ep = s.get("episode", 1)
            airing_ts = s.get("airingAt", 0)
            countdown = schedule_service.format_countdown(airing_ts)
            ist_time = schedule_service.format_ist_time(airing_ts)
            genres = ", ".join(media.get("genres", [])[:2]) or "Anime"
            score = media.get("averageScore")
            score_str = f"⭐ {score}%" if score else ""

            lines.append(
                f"<b>{idx}. {anime_title}</b>\n"
                f"   ├ 🎬 <b>Episode:</b> <code>{ep}</code>\n"
                f"   ├ ⏰ <b>Release:</b> <code>{countdown}</code>\n"
                f"   ├ 🕐 <b>Time:</b> {ist_time}\n"
                f"   └ 🏷 <b>Info:</b> {genres} {score_str}"
            )

    lines.append("──────────────────────────")
    lines.append("<i>Click buttons below to switch days or view upcoming!</i>")
    return "\n".join(lines), total_pages


_format_classic_schedule_text = _format_schedule_text


def _format_modern_schedule_screen(
    schedules: list[dict],
    mode: str,
    page: int,
    selected_day: int | None = None,
) -> tuple[TelegramScreen, int]:
    """Build dark-cinematic TelegramScreen for schedule views."""
    if mode == "upcoming":
        heading = "UPCOMING ANIME SCHEDULE"
        rich_title = "🔜 Upcoming Schedule (48h)"
    elif mode == "week":
        day_name = DAY_NAMES[selected_day] if selected_day is not None and 0 <= selected_day < 7 else "Weekly"
        heading = f"{day_name.upper()} SCHEDULE"
        rich_title = f"📆 {day_name} Schedule"
    else:
        heading = "TODAY'S ANIME SCHEDULE"
        rich_title = "📅 Today's Schedule"

    if not schedules:
        fallback = (
            f"📅  <b>{heading}</b>\n"
            f"{LINE}\n\n"
            f"<blockquote><i>No scheduled releases found for this window.</i></blockquote>"
        )
        rich = (
            f"<h1>{rich_title}</h1>"
            "<blockquote>No scheduled releases found for this window.</blockquote>"
            "<footer>Switch day or mode below.</footer>"
        )
        return TelegramScreen(fallback, rich), 1

    total_items = len(schedules)
    total_pages = max(1, math.ceil(total_items / ITEMS_PER_PAGE))
    page = max(1, min(page, total_pages))

    start_idx = (page - 1) * ITEMS_PER_PAGE
    page_items = schedules[start_idx : start_idx + ITEMS_PER_PAGE]

    blocks: list[str] = []
    rich_items: list[str] = []

    for idx, s in enumerate(page_items, start=start_idx + 1):
        if s.get("source") == "animedubhindi":
            anime_title = html.escape(s.get("title", "Unknown Anime"))
            season_str = s.get("season", "Season 1")
            ep = s.get("episode", 1)
            day_str = html.escape(str(s.get("day", "Today")))
            time_str = html.escape(str(s.get("time", "")))
            audio_str = html.escape(str(s.get("audio", "Hindi Dub")))
            m_s = re.search(r"\d+", str(season_str))
            s_num = int(m_s.group(0)) if m_s else 1
            ep_code = f"S{s_num:02d} · EP {ep:02d}"
            meta = f"<code>{ep_code}</code> {DOT} {day_str} {time_str} IST {DOT} 🇮🇳 {audio_str}"
            blocks.append(f"<b>{idx}. {anime_title}</b>\n{BULLET} {meta}")
            rich_items.append(f"<li><b>{anime_title}</b> — {meta}</li>")
        else:
            media = s.get("media", {})
            title_dict = media.get("title", {})
            anime_title = html.escape(title_dict.get("english") or title_dict.get("romaji") or "Unknown Anime")
            ep = s.get("episode", 1)
            airing_ts = s.get("airingAt", 0)
            ist_time = schedule_service.format_ist_time(airing_ts) if airing_ts else "TBA"
            countdown = schedule_service.format_countdown(airing_ts) if airing_ts else "Upcoming"
            ep_code = f"S01 · EP {ep:02d}"
            meta = f"<code>{ep_code}</code> {DOT} {countdown} {DOT} {ist_time}"
            blocks.append(f"<b>{idx}. {anime_title}</b>\n{BULLET} {meta}")
            rich_items.append(f"<li><b>{anime_title}</b> — {meta}</li>")

    fallback = (
        f"📅  <b>{heading}</b>  {DOT}  Page {page}/{total_pages}\n"
        f"{LINE}\n\n"
        + "\n\n".join(blocks)
        + f"\n\n{LINE}"
    )
    rich = (
        f"<h1>{rich_title}</h1>"
        f"<p>Page <b>{page}</b> of <b>{total_pages}</b> {DOT} {total_items} release(s)</p>"
        f"<ul>{''.join(rich_items)}</ul>"
        "<footer>Times shown in IST.</footer>"
    )
    return TelegramScreen(fallback, rich), total_pages


def _format_modern_schedule_text(
    schedules: list[dict],
    mode: str,
    page: int,
) -> tuple[str, int]:
    screen, total_pages = _format_modern_schedule_screen(schedules, mode, page)
    return screen.text, total_pages


async def cmd_schedule(client: Client, message: Message):
    """Handle /schedule command — show today's anime release schedule."""
    from bot.database import db
    sched_style = await db.get_sched_style() if db else "modern"

    status_msg = await message.reply_text("🔄 <i>Fetching anime schedule...</i>", parse_mode=enums.ParseMode.HTML)
    schedules = await schedule_service.get_today_schedule()

    if sched_style == "modern":
        screen, total_pages = _format_modern_schedule_screen(schedules, mode="today", page=1)
        markup = _build_modern_schedule_markup("today", page=1, total_pages=total_pages)
    else:
        text, total_pages = _format_schedule_text(schedules, mode="today", page=1)
        screen = TelegramScreen(text)
        markup = _build_schedule_menu_markup("today", page=1, total_pages=total_pages)

    try:
        await edit_screen(status_msg, screen, reply_markup=markup)
    except Exception as e:
        log.warning("Failed displaying schedule: %s", e)


async def schedule_callback(client: Client, query: CallbackQuery):
    """Handle schedule navigation buttons."""
    data = query.data
    if data == "sch:noop":
        await query.answer()
        return

    if data == "sch:close":
        try:
            await query.message.delete()
        except Exception:
            pass
        await query.answer("Schedule closed.")
        return

    from bot.database import db
    sched_style = await db.get_sched_style() if db else "modern"

    parts = data.split(":")
    mode = parts[1] if len(parts) > 1 else "today"

    selected_day = None
    page = 1

    if mode == "week":
        selected_day = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
        schedules = await schedule_service.get_day_schedule(selected_day)
    elif mode == "upcoming":
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
        schedules = await schedule_service.get_upcoming_schedule(hours=48)
    else:  # today
        mode = "today"
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
        schedules = await schedule_service.get_today_schedule()

    if sched_style == "modern":
        screen, total_pages = _format_modern_schedule_screen(
            schedules, mode=mode, page=page, selected_day=selected_day
        )
        markup = _build_modern_schedule_markup(
            mode, page=page, total_pages=total_pages, selected_day=selected_day
        )
    else:
        text, total_pages = _format_schedule_text(schedules, mode=mode, page=page, selected_day=selected_day)
        screen = TelegramScreen(text)
        markup = _build_schedule_menu_markup(mode, page=page, total_pages=total_pages, selected_day=selected_day)

    try:
        await edit_screen(query.message, screen, reply_markup=markup)
        await query.answer()
    except Exception as e:
        log.debug("Schedule edit error: %s", e)
        await query.answer()

