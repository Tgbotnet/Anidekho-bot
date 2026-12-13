"""Inline keyboard builders — Netflix/Crunchyroll dark-cinematic theme.

Clean, spacious button layouts with minimal emoji.  Labels use
typographic accents (· ▸ ◂) instead of cluttered pictograms.
"""

from __future__ import annotations
from bot.telegram.types import InlineKeyboardButton, InlineKeyboardMarkup

from api.models import (
    SearchResult, Series, Season, Episode, VideoServer,
    Category, PaginatedResult, Quality,
)
from config.settings import settings
from utils.helpers import short_slug
from bot.slug_store import pack_episode_slug, pack_series_slug, pack_slug
from bot.emojis import DOT

S = settings.bot


def _safe_cb(data: str) -> str:
    encoded = data.encode("utf-8")
    if len(encoded) <= 64:
        return data
    return data[:64]


def _safe_url_btn(label: str, url: str) -> InlineKeyboardButton | None:
    if url and url.startswith("https://"):
        return InlineKeyboardButton(label, url=url)
    return None


# ═══════════════════════════════════════════════════════════════════════
#  Main Menu
# ═══════════════════════════════════════════════════════════════════════

def main_menu(invite_link: str | None = None) -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton("▸ Recent", callback_data="rp:1"),
            InlineKeyboardButton("▸ Sources", callback_data="bs:menu"),
            InlineKeyboardButton("▸ Genres", callback_data="m:genres"),
        ],
        [
            InlineKeyboardButton("📅 Schedule", callback_data="sch:today:1"),
        ],
    ]
    if invite_link:
        buttons.append([InlineKeyboardButton("📡  Join Channel", url=invite_link)])
    return InlineKeyboardMarkup(buttons)


# ═══════════════════════════════════════════════════════════════════════
#  Source Browser
# ═══════════════════════════════════════════════════════════════════════

_SOURCE_BADGES = {
    "AnimeDekho": "🍿",
    "DeadToons": "💀",
    "ToonFlix": "⚡",
    "AnimeDrive": "🚗",
    "AnimeDubHindi": "🎙",
    "ToonWorld4All": "🌍",
    "RareAnimes": "💎",
    "TOONo": "🎭",
    "ToonAnime": "📺",
    "4KHDHub": "🎬",
}


def browse_source_menu(
    sources: list[str] | list[tuple[str, str, str]],
    default_source: str | None = None,
) -> InlineKeyboardMarkup:
    buttons = []
    row = []
    for item in sources:
        name = item[0] if isinstance(item, (tuple, list)) else item
        emoji = item[2] if isinstance(item, (tuple, list)) and len(item) > 2 else _SOURCE_BADGES.get(name, "🎬")
        star = " ★" if default_source and name.lower() == default_source.lower() else ""
        cb = _safe_cb(f"bs:{name}:1")
        row.append(InlineKeyboardButton(f"{emoji} {name}{star}", callback_data=cb))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([
        InlineKeyboardButton("▸ Recent", callback_data="rp:1"),
        _menu_btn(),
    ])
    return InlineKeyboardMarkup(buttons)


def browse_source_page(
    items: list[SearchResult],
    source_name: str,
    page: int,
    has_next: bool = True,
) -> InlineKeyboardMarkup:
    buttons = []
    for it in items[: S.items_per_page]:
        cb = _safe_cb(f"sr:{pack_series_slug(it.slug)}")
        title = it.title
        tag = f" [{source_name}]"
        if title.endswith(tag):
            title = title[:-len(tag)]
        buttons.append([InlineKeyboardButton(f"▸ {title[:44]}", callback_data=cb)])

    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◂ Prev", callback_data=_safe_cb(f"bs:{source_name}:{page - 1}")))
    if has_next:
        nav.append(InlineKeyboardButton("Next ▸", callback_data=_safe_cb(f"bs:{source_name}:{page + 1}")))
    if nav:
        buttons.append(nav)

    buttons.append([
        InlineKeyboardButton("↻ Sources", callback_data="bs:menu"),
        _menu_btn(),
    ])
    return InlineKeyboardMarkup(buttons)


# ═══════════════════════════════════════════════════════════════════════
#  Search Results
# ═══════════════════════════════════════════════════════════════════════

def search_results(results: list[SearchResult]) -> InlineKeyboardMarkup:
    buttons = []
    for r in results[: S.max_search_results]:
        prefix = "sr" if r.is_series else "mr"
        icon = "📺" if r.is_series else "🎬"
        cb = _safe_cb(f"{prefix}:{pack_slug(r.slug)}")
        buttons.append([InlineKeyboardButton(f"{icon}  {r.title[:44]}", callback_data=cb)])
    buttons.append([_menu_btn()])
    return InlineKeyboardMarkup(buttons)


# ═══════════════════════════════════════════════════════════════════════
#  Listings (generic paginated)
# ═══════════════════════════════════════════════════════════════════════

def listing_page(
    items: list[SearchResult],
    page: int,
    max_page: int,
    prefix: str,
    item_prefix: str,
    emoji: str,
) -> InlineKeyboardMarkup:
    buttons = []
    for it in items[: S.items_per_page]:
        cb = _safe_cb(f"{item_prefix}:{pack_slug(it.slug)}")
        buttons.append([InlineKeyboardButton(f"{emoji}  {it.title[:44]}", callback_data=cb)])
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◂ Prev", callback_data=f"{prefix}:{page - 1}"))
    if page < max_page:
        nav.append(InlineKeyboardButton("Next ▸", callback_data=f"{prefix}:{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([_menu_btn()])
    return InlineKeyboardMarkup(buttons)


# ═══════════════════════════════════════════════════════════════════════
#  Season Picker
# ═══════════════════════════════════════════════════════════════════════

def season_picker(series: Series) -> InlineKeyboardMarkup:
    buttons = []
    row = []
    ss = pack_series_slug(series.slug)
    for sn in sorted(series.seasons.keys()):
        ep_count = series.seasons[sn].episode_count
        cb = _safe_cb(f"se:{ss}:{sn}")
        row.append(InlineKeyboardButton(f"S{sn} · {ep_count}ep", callback_data=cb))
        if len(row) >= S.seasons_per_row:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    for sn in sorted(series.seasons.keys()):
        cb = _safe_cb(f"bat:{ss}:{sn}")
        buttons.append([InlineKeyboardButton(
            f"⬇  Batch S{sn}", callback_data=cb
        )])
    buttons.append([
        InlineKeyboardButton("◂ Back", callback_data="rp:1"),
        _menu_btn(),
    ])
    return InlineKeyboardMarkup(buttons)


# ═══════════════════════════════════════════════════════════════════════
#  Episode Picker
# ═══════════════════════════════════════════════════════════════════════

def episode_picker(
    series_slug: str,
    season: int,
    episodes: list[Episode],
) -> InlineKeyboardMarkup:
    buttons = []
    row = []
    for ep in episodes:
        cb = _safe_cb(f"ep:{pack_episode_slug(ep.slug, season, ep.number)}")
        row.append(InlineKeyboardButton(f"{ep.number}", callback_data=cb))
        if len(row) >= S.episodes_per_row:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    ss = pack_series_slug(series_slug)
    cb = _safe_cb(f"bat:{ss}:{season}")
    buttons.append([InlineKeyboardButton(
        f"⬇  Batch S{season}", callback_data=cb
    )])
    buttons.append([
        InlineKeyboardButton("◂ Seasons", callback_data=_safe_cb(f"sr:{ss}")),
        _menu_btn(),
    ])
    return InlineKeyboardMarkup(buttons)


# ═══════════════════════════════════════════════════════════════════════
#  Quality Pickers
# ═══════════════════════════════════════════════════════════════════════

QUALITY_CODE_MAP = {
    "4": ("480p", "480p  SD"),
    "7": ("720p", "720p  HD"),
    "1": ("1080p", "1080p  FHD"),
    "k": ("4K", "4K  UHD"),
}


def batch_quality_picker(series_slug: str, season: int) -> InlineKeyboardMarkup:
    buttons = []
    ss = pack_series_slug(series_slug)
    row: list[InlineKeyboardButton] = []
    for q in settings.site.default_qualities:
        cb = _safe_cb(f"bq:{ss}:{season}:{q}")
        row.append(InlineKeyboardButton(f"⬇ {q}", callback_data=cb))
        if len(row) >= 2:
            buttons.append(row)
            row = []
    if row:
        row.append(InlineKeyboardButton("⬇ All", callback_data=_safe_cb(f"bq:{ss}:{season}:all")))
        buttons.append(row)
    else:
        buttons.append([InlineKeyboardButton("⬇ All Qualities", callback_data=_safe_cb(f"bq:{ss}:{season}:all"))])

    buttons.append([InlineKeyboardButton("✦ Multi-Select", callback_data=_safe_cb(f"mq_o:bq:{season}:{ss}"))])
    buttons.append([
        InlineKeyboardButton("◂ Cancel", callback_data=_safe_cb(f"se:{ss}:{season}")),
        _menu_btn(),
    ])
    return InlineKeyboardMarkup(buttons)


def quality_picker(
    qualities: set[str],
    slug: str,
    back_cb: str,
    is_movie: bool = False,
) -> InlineKeyboardMarkup:
    buttons = []
    prefix = "mdl" if is_movie else "dl"
    ss = pack_slug(slug)

    default_q = settings.site.default_qualities
    detected = {q.lower() for q in qualities} if qualities else set()

    row: list[InlineKeyboardButton] = []
    for q in default_q:
        cb = _safe_cb(f"{prefix}:{q}:{ss}")
        available = q in detected or "auto" in detected
        icon = "⬇" if available else "⚡"
        if q.lower() in ("4k", "2160p"):
            label = f"{icon} 4K · UHD"
        elif q == "1080p":
            label = f"{icon} 1080p · FHD"
        elif q == "720p":
            label = f"{icon} 720p · HD"
        elif q == "480p":
            label = f"{icon} 480p · SD"
        else:
            label = f"{icon} {q}"
        row.append(InlineKeyboardButton(label, callback_data=cb))
        if len(row) >= 2:
            buttons.append(row)
            row = []
    if row:
        row.append(InlineKeyboardButton("⬇ All", callback_data=_safe_cb(f"{prefix}:all:{ss}")))
        buttons.append(row)
    else:
        buttons.append([InlineKeyboardButton("⬇ All Qualities", callback_data=_safe_cb(f"{prefix}:all:{ss}"))])

    buttons.append([InlineKeyboardButton("✦ Multi-Select", callback_data=_safe_cb(f"mq_o:{prefix}:{ss}"))])
    buttons.append([InlineKeyboardButton("◂ Back", callback_data=_safe_cb(back_cb)), _menu_btn()])
    return InlineKeyboardMarkup(buttons)


def multi_quality_picker(
    prefix: str,
    slug_payload: str,
    mask: str = "471",
    back_cb: str = "",
) -> InlineKeyboardMarkup:
    buttons = []
    row: list[InlineKeyboardButton] = []
    for code, (q_val, label) in QUALITY_CODE_MAP.items():
        is_sel = code in mask
        icon = "●" if is_sel else "○"
        if is_sel:
            new_m = "".join(c for c in mask if c != code) or "none"
        else:
            new_m = "".join(c for c in "471k" if c in (mask + code))
        cb = _safe_cb(f"mq_t:{prefix}:{new_m}:{slug_payload}")
        row.append(InlineKeyboardButton(f"{icon} {label}", callback_data=cb))
        if len(row) >= 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    selected_codes = [c for c in "471k" if c in mask]
    if selected_codes:
        selected_qualities = [QUALITY_CODE_MAP[c][0] for c in selected_codes]
        q_str = "+".join(selected_qualities)
        if prefix == "bq":
            parts = slug_payload.split(":", 1)
            season_str = parts[0]
            s_slug = parts[1] if len(parts) > 1 else ""
            submit_cb = _safe_cb(f"bq:{s_slug}:{season_str}:{q_str}")
        else:
            submit_cb = _safe_cb(f"{prefix}:{q_str}:{slug_payload}")
        buttons.append([InlineKeyboardButton(f"🚀 Download ({len(selected_codes)})", callback_data=submit_cb)])
    else:
        buttons.append([InlineKeyboardButton("⚠ Select at least 1", callback_data="mq_empty")])

    if not back_cb:
        if prefix == "bq":
            parts = slug_payload.split(":", 1)
            season_str = parts[0]
            s_slug = parts[1] if len(parts) > 1 else ""
            back_cb = f"bat:{s_slug}:{season_str}"
        elif prefix == "mdl":
            back_cb = f"mr:{slug_payload}"
        else:
            back_cb = f"ep:{slug_payload}"
    buttons.append([InlineKeyboardButton("◂ Back", callback_data=_safe_cb(back_cb)), _menu_btn()])
    return InlineKeyboardMarkup(buttons)


# ═══════════════════════════════════════════════════════════════════════
#  Genres
# ═══════════════════════════════════════════════════════════════════════

def genre_list(categories: list[Category]) -> InlineKeyboardMarkup:
    buttons = []
    row = []
    for c in categories:
        cb = _safe_cb(f"ct:{short_slug(c.slug, 50)}:1")
        row.append(InlineKeyboardButton(f"{c.name} ({c.count})", callback_data=cb))
        if len(row) >= 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([_menu_btn()])
    return InlineKeyboardMarkup(buttons)


def category_page(
    items: list[SearchResult],
    cat_slug: str,
    page: int,
    max_page: int,
) -> InlineKeyboardMarkup:
    buttons = []
    for it in items[: S.items_per_page]:
        prefix = "sr" if it.is_series else "mr"
        icon = "📺" if it.is_series else "🎬"
        cb = _safe_cb(f"{prefix}:{pack_slug(it.slug)}")
        buttons.append([InlineKeyboardButton(f"{icon}  {it.title[:44]}", callback_data=cb)])
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◂", callback_data=_safe_cb(f"ct:{short_slug(cat_slug, 50)}:{page - 1}")))
    if page < max_page:
        nav.append(InlineKeyboardButton("▸", callback_data=_safe_cb(f"ct:{short_slug(cat_slug, 50)}:{page + 1}")))
    if nav:
        buttons.append(nav)
    buttons.append([
        InlineKeyboardButton("◂ Genres", callback_data="m:genres"),
        _menu_btn(),
    ])
    return InlineKeyboardMarkup(buttons)


# ═══════════════════════════════════════════════════════════════════════
#  Global
# ═══════════════════════════════════════════════════════════════════════

def _menu_btn() -> InlineKeyboardButton:
    return InlineKeyboardButton("⌂ Menu", callback_data="m:main")
