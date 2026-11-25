"""AnimeDekho thumbnail studio.

The registered ``streaming`` template is a cinematic 1280×720 hero card in the
Netflix key-art tradition: the poster fills the whole canvas, a dark left rail
carries the title typography, and crimson accents mark the metadata. The older
editorial ``aurora`` card remains available under its own name. Historical
template names resolve to the default design so existing installations keep
working.

``enhance_custom_thumbnail`` prepares user-supplied artwork for Telegram video
previews without replacing their image with generated branding.
"""

from __future__ import annotations

import html
import logging
import os
import random
import re
import shutil
from pathlib import Path
from tempfile import gettempdir
from typing import Dict, Type

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

log = logging.getLogger(__name__)

CANVAS_WIDTH = 1280
CANVAS_HEIGHT = 720
PHOTO_EXPORT_MAX_KB = 1800
VIDEO_THUMB_MAX_KB = 190
ART_UPSCALE_MIN_WIDTH = 0

GRADE_CONTRAST = 1.08
GRADE_SATURATION = 1.12
GRADE_SPLIT_TONE = 0.035
GRADE_SPLIT_BLACK = (9, 16, 29)
GRADE_SPLIT_WHITE = (255, 239, 211)
GRADE_BLOOM = 0.045
GRADE_SHARPNESS = 1.035

ASSETS_FONT_DIR = Path(__file__).parent.parent / "assets" / "fonts"
FONT_PATHS = [
    str(ASSETS_FONT_DIR / "Montserrat-Bold.ttf"),
    str(ASSETS_FONT_DIR / "Montserrat-ExtraBold.ttf"),
    str(ASSETS_FONT_DIR / "Montserrat-SemiBold.ttf"),
    str(ASSETS_FONT_DIR / "Montserrat-Regular.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/Library/Fonts/Arial.ttf",
]


# ── Shared image and typography helpers ─────────────────────────────────────


def _get_font(size: int, bold: bool = True, weight: str = "") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load the bundled Montserrat family, with portable system fallbacks."""
    filenames = {
        "extrabold": "Montserrat-ExtraBold.ttf",
        "bold": "Montserrat-Bold.ttf",
        "semibold": "Montserrat-SemiBold.ttf",
        "medium": "Montserrat-Medium.ttf",
        "regular": "Montserrat-Regular.ttf",
    }
    if weight:
        candidate = ASSETS_FONT_DIR / filenames.get(weight.lower(), "Montserrat-Regular.ttf")
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size)

    candidate = ASSETS_FONT_DIR / ("Montserrat-Bold.ttf" if bold else "Montserrat-Medium.ttf")
    if candidate.exists():
        return ImageFont.truetype(str(candidate), size)

    for path in FONT_PATHS:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _clean_text(text: str) -> str:
    """Remove emoji and unsupported symbols that would render as empty boxes."""
    if not text:
        return ""
    cleaned = re.sub(
        r"[\U00010000-\U0010ffff\u2600-\u27bf\u2300-\u23ff\u2b50\u2b55\u200d\ufe0f]",
        "",
        str(text),
    )
    return " ".join(cleaned.split()).strip()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font) -> int:
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0]


def _center_text_y(draw: ImageDraw.ImageDraw, text: str, font, top: int, height: int) -> int:
    box = draw.textbbox((0, 0), text, font=font)
    return top + (height - (box[3] - box[1])) // 2 - box[1]


def _round_corners(img: Image.Image, radius: int) -> Image.Image:
    """Round an image's corners with a supersampled antialiased mask."""
    scale = 2
    mask = Image.new("L", (img.width * scale, img.height * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, img.width * scale, img.height * scale),
        radius=radius * scale,
        fill=255,
    )
    mask = mask.resize(img.size, Image.Resampling.LANCZOS)
    output = img.convert("RGBA").copy()
    output.putalpha(mask)
    return output


def _cover(img: Image.Image, size: tuple[int, int], focus_y: float = 0.24) -> Image.Image:
    """Resize and crop an image to fill *size* while retaining its focal area."""
    width, height = size
    scale = max(width / img.width, height / img.height)
    resized = img.resize(
        (max(width, round(img.width * scale)), max(height, round(img.height * scale))),
        Image.Resampling.LANCZOS,
    )
    left = max(0, (resized.width - width) // 2)
    top = max(0, round((resized.height - height) * focus_y))
    return resized.crop((left, top, left + width, top + height))


def _upscale_art(im: Image.Image, min_width: int = ART_UPSCALE_MIN_WIDTH) -> Image.Image:
    """Compatibility shim: preserve source pixels until final composition."""
    if min_width <= 0 or im.width >= min_width:
        return im
    ratio = min_width / im.width
    return im.resize((min_width, max(1, round(im.height * ratio))), Image.Resampling.LANCZOS)


def _resolve_poster_image(poster_path: str) -> Image.Image | None:
    """Load artwork, falling back to the bundled banner for missing sources."""
    target = poster_path if poster_path and os.path.exists(poster_path) else ""
    if not target:
        banner = Path(__file__).parent.parent / "assets" / "banner.png"
        target = str(banner) if banner.exists() else ""
    if not target:
        return None
    try:
        with Image.open(target) as image:
            return _upscale_art(image.convert("RGBA"))
    except Exception as exc:
        log.debug("Failed loading poster image: %s", exc)
        return None


def _load_logo_image(logo_path: str) -> Image.Image | None:
    if not logo_path or not os.path.exists(str(logo_path)):
        return None
    try:
        with Image.open(logo_path) as image:
            return image.convert("RGBA")
    except Exception as exc:
        log.debug("Failed loading brand logo: %s", exc)
        return None


def _wrap_and_fit_title(
    draw: ImageDraw.ImageDraw,
    title: str,
    max_w: int,
    base_size: int = 58,
    min_size: int = 34,
    max_lines: int = 3,
) -> tuple[list[str], ImageFont.FreeTypeFont | ImageFont.ImageFont, int]:
    """Fit a complete title into the available width before reducing its size."""
    clean = _clean_text(re.sub(r"\[.*?\]|\(.*?\)", "", title).strip()) or title[:48]
    words = clean.split()

    for size in range(base_size, min_size - 1, -2):
        font = _get_font(size, weight="extrabold")
        lines: list[str] = []
        current: list[str] = []
        fits = True
        for word in words:
            candidate = " ".join(current + [word])
            if _text_width(draw, candidate, font) <= max_w:
                current.append(word)
                continue
            if current:
                lines.append(" ".join(current))
            current = [word]
            if len(lines) >= max_lines:
                fits = False
                break
        if current and fits:
            lines.append(" ".join(current))
        if fits and len(lines) <= max_lines:
            return lines, font, round(size * 1.16)

    font = _get_font(min_size, weight="extrabold")
    lines = []
    current: list[str] = []
    for word in words:
        candidate = " ".join(current + [word])
        if _text_width(draw, candidate, font) <= max_w:
            current.append(word)
        else:
            if current:
                lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))
    return lines[:max_lines], font, round(min_size * 1.16)


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    """Word-wrap body copy and add an ellipsis only when text is truncated."""
    lines: list[str] = []
    current = ""
    truncated = False
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if _text_width(draw, candidate, font) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
        if len(lines) >= max_lines:
            truncated = True
            current = ""
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    elif current:
        truncated = True

    lines = lines[:max_lines]
    if truncated and lines:
        last = lines[-1].rstrip(" .")
        while last and _text_width(draw, last + "…", font) > max_width:
            last = last.rsplit(" ", 1)[0] if " " in last else ""
        lines[-1] = (last + "…") if last else "…"
    return lines


def _format_audio_tag(audio: str) -> str:
    value = _clean_text(audio).upper()
    if not value:
        return "HINDI DUBBED"
    if "HINDI" in value and "DUB" not in value:
        return "HINDI DUBBED"
    if "MULTI" in value and "AUDIO" not in value:
        return "MULTI AUDIO"
    return value


def _quality_tag(quality: str) -> str:
    value = _clean_text(quality or "HD").upper()
    return "4K" if "2160" in value else value.split(" • ")[0]


def _tracked_text(draw: ImageDraw.ImageDraw, xy, text: str, font, fill, tracking: int = 2) -> int:
    x, y = xy
    for char in text:
        draw.text((x, y), char, font=font, fill=fill)
        x += _text_width(draw, char, font) + tracking
    return x - xy[0]


def _save_optimized_jpeg(img: Image.Image, output_path: str, max_kb: int = PHOTO_EXPORT_MAX_KB) -> str:
    """Export a detailed progressive JPEG without the old aggressive size cap."""
    final = img.convert("RGB").filter(ImageFilter.UnsharpMask(radius=0.65, percent=55, threshold=4))
    quality = 96
    while quality >= 75:
        final.save(
            output_path,
            "JPEG",
            quality=quality,
            optimize=True,
            progressive=True,
            subsampling=0,
            dpi=(300, 300),
        )
        if os.path.getsize(output_path) <= max_kb * 1024:
            break
        quality -= 3
    return output_path


# ── Telegram video-preview enhancement ──────────────────────────────────────


def enhance_custom_thumbnail(
    input_path: str,
    output_path: str | None = None,
    target_width: int = 320,
    target_height: int = 180,
) -> str | None:
    """Fit custom artwork into Telegram's 320×180 JPEG preview constraints."""
    if not input_path or not os.path.exists(input_path):
        return None
    output_path = output_path or os.path.join(
        gettempdir(), f"enhanced_thumb_{os.getpid()}_{random.randint(1000, 9999)}.jpg"
    )

    try:
        with Image.open(input_path) as source:
            if source.width <= 0 or source.height <= 0:
                return None
            if (
                source.format == "JPEG"
                and source.size == (target_width, target_height)
                and os.path.getsize(input_path) < VIDEO_THUMB_MAX_KB * 1024
            ):
                if os.path.abspath(input_path) != os.path.abspath(output_path):
                    shutil.copyfile(input_path, output_path)
                return output_path

            image = source.convert("RGBA")
            size = (target_width, target_height)
            aspect = image.width / image.height
            if 1.65 <= aspect <= 1.90:
                canvas = image.resize(size, Image.Resampling.LANCZOS)
            else:
                backdrop = _cover(image, size)
                backdrop = backdrop.filter(ImageFilter.GaussianBlur(radius=18))
                backdrop = ImageEnhance.Brightness(backdrop).enhance(0.52)
                canvas = Image.new("RGBA", size, (7, 12, 19, 255))
                canvas.alpha_composite(backdrop)

                padding = 10
                scale = min(
                    (target_width - padding * 2) / image.width,
                    (target_height - padding * 2) / image.height,
                )
                foreground = image.resize(
                    (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                    Image.Resampling.LANCZOS,
                )
                foreground = _round_corners(foreground, radius=8)
                x = (target_width - foreground.width) // 2
                y = (target_height - foreground.height) // 2

                shadow_mask = Image.new("L", size, 0)
                ImageDraw.Draw(shadow_mask).rounded_rectangle(
                    (x, y + 3, x + foreground.width, y + foreground.height + 3),
                    radius=8,
                    fill=190,
                )
                shadow = Image.new("RGBA", size, (0, 0, 0, 0))
                shadow.putalpha(shadow_mask.filter(ImageFilter.GaussianBlur(radius=6)))
                canvas.alpha_composite(shadow, (0, 3))
                canvas.alpha_composite(foreground, (x, y))
                ImageDraw.Draw(canvas).rounded_rectangle(
                    (x, y, x + foreground.width - 1, y + foreground.height - 1),
                    radius=8,
                    outline=(190, 242, 98, 125),
                    width=1,
                )

            canvas = ImageEnhance.Contrast(canvas.convert("RGB")).enhance(1.04)
            canvas = ImageEnhance.Color(canvas).enhance(1.06)
            quality = 96
            while quality >= 75:
                canvas.save(
                    output_path,
                    "JPEG",
                    quality=quality,
                    optimize=True,
                    progressive=True,
                    subsampling=0,
                    dpi=(300, 300),
                )
                if os.path.getsize(output_path) < VIDEO_THUMB_MAX_KB * 1024:
                    break
                quality -= 3
            return output_path
    except Exception as exc:
        log.error("Failed enhancing custom thumbnail: %s", exc, exc_info=True)
        return None


# ── Reusable cinematic effects (kept public for existing integrations/tests) ─


def _grad_color(stops: list, position: float) -> tuple:
    if position <= stops[0][0]:
        return stops[0][1]
    for (start, first), (end, second) in zip(stops, stops[1:]):
        if position <= end:
            amount = (position - start) / max(1e-6, end - start)
            return tuple(round(first[i] + (second[i] - first[i]) * amount) for i in range(len(first)))
    return stops[-1][1]


def _multi_gradient(size, stops, horizontal: bool = True) -> Image.Image:
    width, height = max(1, size[0]), max(1, size[1])
    gradient = Image.new("RGBA", (width, height), stops[0][1])
    draw = ImageDraw.Draw(gradient)
    length = width if horizontal else height
    for index in range(length):
        color = _grad_color(stops, index / max(1, length - 1))
        draw.line(
            (index, 0, index, height) if horizontal else (0, index, width, index),
            fill=color,
        )
    return gradient


def _rounded_gradient_layer(canvas_size, box, radius: int, stops, horizontal: bool = True) -> Image.Image:
    x1, y1, x2, y2 = (round(value) for value in box)
    gradient = _multi_gradient((max(1, x2 - x1), max(1, y2 - y1)), stops, horizontal)
    layer = Image.new("RGBA", canvas_size, (0, 0, 0, 0))
    mask = Image.new("L", gradient.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, gradient.width, gradient.height), radius=radius, fill=255)
    layer.paste(gradient, (x1, y1), mask)
    return layer


def _radial_glow(canvas_size, center, radius: int, color, max_alpha: int = 60) -> Image.Image:
    layer = Image.new("RGBA", canvas_size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    cx, cy = center
    for index in range(36, 0, -1):
        amount = index / 36
        current_radius = radius * amount
        alpha = round(max_alpha * ((1 - amount) ** 1.6))
        draw.ellipse(
            (cx - current_radius, cy - current_radius, cx + current_radius, cy + current_radius),
            fill=tuple(color) + (alpha,),
        )
    return layer.filter(ImageFilter.GaussianBlur(radius=28))


def _cinematic_color_grade(image: Image.Image) -> Image.Image:
    graded = ImageEnhance.Contrast(image.convert("RGB")).enhance(GRADE_CONTRAST)
    graded = ImageEnhance.Color(graded).enhance(GRADE_SATURATION)
    luminance = ImageOps.grayscale(graded)
    split = ImageOps.colorize(luminance, black=GRADE_SPLIT_BLACK, white=GRADE_SPLIT_WHITE)
    graded = Image.blend(graded, split, GRADE_SPLIT_TONE)

    highlight_mask = luminance.point(lambda value: max(0, min(255, (value - 178) * 255 // 77)))
    highlights = Image.new("RGB", graded.size, (0, 0, 0))
    highlights.paste(graded, mask=highlight_mask)
    bloom = highlights.filter(ImageFilter.GaussianBlur(radius=max(8, round(min(graded.size) * 0.026))))
    graded = Image.blend(graded, ImageChops.screen(graded, bloom), GRADE_BLOOM)
    return ImageEnhance.Sharpness(graded).enhance(GRADE_SHARPNESS)


def _build_edge_vignette(size, max_alpha: int = 54) -> Image.Image:
    width, height = max(1, size[0]), max(1, size[1])
    mask = Image.new("L", (width, height), max(0, min(255, max_alpha)))
    margin_x, margin_y = round(width * 0.12), round(height * 0.12)
    ImageDraw.Draw(mask).ellipse((margin_x, margin_y, width - margin_x, height - margin_y), fill=0)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=max(8, round(min(width, height) * 0.10))))
    layer = Image.new("RGBA", (width, height), (4, 6, 18, 0))
    layer.putalpha(mask)
    return layer


def _horizontal_fade_mask(size, fade_start: int, fade_end: int) -> Image.Image:
    width, height = max(1, size[0]), max(1, size[1])
    fade_start = max(0, min(width, round(fade_start)))
    fade_end = max(0, min(width, round(fade_end)))
    if fade_end <= fade_start:
        raise ValueError("fade_end must be greater than fade_start")
    mask = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(mask)
    span = fade_end - fade_start
    for x in range(fade_start, width):
        draw.line((x, 0, x, height), fill=0 if x >= fade_end else round(255 * (fade_end - x) / span))
    return mask


def _particle_overlay(size, seed: int) -> Image.Image:
    """Deterministic restrained light flecks, retained for visual-effect users."""
    width, height = max(1, size[0]), max(1, size[1])
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if width < 24 or height < 32:
        return layer
    rng = random.Random(int(seed) & 0xFFFFFFFF)
    draw = ImageDraw.Draw(layer)
    palette = ((236, 244, 255), (190, 242, 98), (157, 221, 255))
    for index in range(max(12, width * height // 10000)):
        x = rng.randint(round(width * 0.55), max(round(width * 0.55), width - 8))
        y = rng.randint(12, height - 24)
        radius = rng.choice((1, 1, 1, 2))
        color = rng.choice(palette) + (rng.randint(30, 80),)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
        if index % 15 == 0:
            draw.line((x - 4, y, x + 4, y), fill=color, width=1)
            draw.line((x, y - 4, x, y + 4), fill=color, width=1)
    return layer


def _apply_film_grain(image: Image.Image, seed: int, opacity: float = 0.045) -> Image.Image:
    rgb = image.convert("RGB")
    width, height = rgb.size
    grain_size = (max(1, width // 3), max(1, height // 3))
    rng = random.Random((int(seed) ^ 0x9E3779B9) & 0xFFFFFFFF)
    grain = Image.new("L", grain_size)
    grain.putdata([rng.randint(104, 152) for _ in range(grain_size[0] * grain_size[1])])
    grain = grain.resize((width, height), Image.Resampling.BICUBIC)
    return Image.blend(rgb, Image.merge("RGB", (grain, grain, grain)), opacity)


# ── Template registry ────────────────────────────────────────────────────────

TEMPLATES: Dict[str, Type["BaseThumbnailTemplate"]] = {}


def register_template(name: str):
    def decorator(cls: Type["BaseThumbnailTemplate"]):
        TEMPLATES[name.lower().strip()] = cls
        return cls
    return decorator


class BaseThumbnailTemplate:
    name = "base"
    display_name = "Base Template"
    description = "Base thumbnail template"

    def generate(self, *args, **kwargs) -> str | None:
        raise NotImplementedError


@register_template("aurora")
class StreamingCardTemplate(BaseThumbnailTemplate):
    """Aurora editorial card with an inset poster and a clean copy rail."""

    name = "aurora"
    display_name = "Aurora Editorial"
    description = "Floating anime artwork, crisp typography and restrained mint accents."

    ACCENT = (190, 242, 98, 255)
    ACCENT_SECONDARY = (87, 214, 181, 255)
    INK = (7, 12, 19, 255)
    TEXT = (247, 250, 252, 255)
    MUTED = (164, 177, 188, 255)

    TEXT_AREA_RATIO = 0.58
    POSTER_AREA_RATIO = 0.42
    BLUR_AREA_RATIO = 1.0
    TEXT_AREA_WIDTH = int(CANVAS_WIDTH * TEXT_AREA_RATIO)
    BLUR_AREA_WIDTH = int(CANVAS_WIDTH * BLUR_AREA_RATIO)
    POSTER_AREA_X = TEXT_AREA_WIDTH
    POSTER_AREA_WIDTH = CANVAS_WIDTH - POSTER_AREA_X
    POSTER_BOX_WIDTH = 448
    POSTER_BOX_HEIGHT = 640
    POSTER_BOX_X = POSTER_AREA_X + (POSTER_AREA_WIDTH - POSTER_BOX_WIDTH) // 2
    RAIL_X = 64
    RAIL_RIGHT_PADDING = 40
    RAIL_W = TEXT_AREA_WIDTH - RAIL_X - RAIL_RIGHT_PADDING
    ART_BOX_RATIO = POSTER_BOX_WIDTH / CANVAS_WIDTH
    TITLE_BASE_SIZE = 58
    TITLE_MIN_SIZE = 34
    EPISODE_SEASON_SIZE = 17
    EPISODE_COUNT_SIZE = 21
    EPISODE_CHIP_HEIGHT = 0  # Metadata is now intentionally unboxed.
    SYNOPSIS_MAX_LINES = 3

    def _background(self, art: Image.Image | None, seed: int) -> Image.Image:
        size = (CANVAS_WIDTH, CANVAS_HEIGHT)
        if art is None:
            canvas = _multi_gradient(
                size,
                [(0.0, (5, 12, 18, 255)), (0.55, (13, 28, 31, 255)), (1.0, (13, 23, 35, 255))],
            )
        else:
            background = _cover(_cinematic_color_grade(art), size)
            background = background.filter(ImageFilter.GaussianBlur(radius=30))
            background = ImageEnhance.Brightness(background).enhance(0.50)
            canvas = background.convert("RGBA")

        canvas.alpha_composite(_radial_glow(size, (820, 96), 430, (133, 193, 104), 48))
        canvas.alpha_composite(_radial_glow(size, (520, 670), 440, (43, 122, 121), 32))
        canvas.alpha_composite(_multi_gradient(
            size,
            [
                (0.0, (5, 10, 16, 245)),
                (0.38, (6, 12, 18, 232)),
                (0.57, (7, 13, 19, 178)),
                (0.78, (5, 10, 16, 64)),
                (1.0, (5, 10, 16, 84)),
            ],
        ))
        canvas.alpha_composite(_multi_gradient(
            size,
            [(0.0, (2, 7, 12, 54)), (0.56, (2, 7, 12, 0)), (1.0, (2, 7, 12, 108))],
            horizontal=False,
        ))
        canvas.alpha_composite(_build_edge_vignette(size, max_alpha=28))
        return _apply_film_grain(canvas, seed).convert("RGBA")

    def _poster(self, canvas: Image.Image, art: Image.Image | None) -> tuple[int, int, int, int] | None:
        if art is None:
            return None
        portrait = art.width / max(1, art.height) < 1.30
        box_width, box_height = self.POSTER_BOX_WIDTH, self.POSTER_BOX_HEIGHT
        if portrait:
            scale = min(box_width / art.width, box_height / art.height)
            width = max(1, round(art.width * scale))
            height = max(1, round(art.height * scale))
            sharp = art.resize((width, height), Image.Resampling.LANCZOS)
        else:
            width, height = box_width, box_height
            sharp = _cover(_cinematic_color_grade(art), (width, height)).convert("RGBA")

        area_center = self.POSTER_AREA_X + self.POSTER_AREA_WIDTH // 2
        x = area_center - width // 2
        y = (CANVAS_HEIGHT - height) // 2
        radius = 24

        shadow_mask = Image.new("L", canvas.size, 0)
        ImageDraw.Draw(shadow_mask).rounded_rectangle(
            (x + 4, y + 12, x + width + 4, y + height + 12),
            radius=radius,
            fill=205,
        )
        shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        shadow.putalpha(shadow_mask.filter(ImageFilter.GaussianBlur(radius=22)))
        canvas.alpha_composite(shadow, (0, 9))

        glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle(
            (x - 4, y - 4, x + width + 4, y + height + 4),
            radius=radius + 4,
            outline=(153, 224, 128, 100),
            width=3,
        )
        canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(radius=8)))
        canvas.alpha_composite(_round_corners(sharp, radius), (x, y))

        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle(
            (x, y, x + width - 1, y + height - 1),
            radius=radius,
            outline=(239, 255, 231, 90),
            width=1,
        )
        draw.rounded_rectangle(
            (x - 9, y + 58, x - 5, y + 142),
            radius=2,
            fill=self.ACCENT,
        )
        return x, y, width, height

    def _brand(self, canvas: Image.Image, brand: str, logo_path: str) -> None:
        draw = ImageDraw.Draw(canvas)
        x, y, side = self.RAIL_X, 40, 42
        logo = _load_logo_image(logo_path)
        if logo is not None:
            logo = _cover(logo, (side, side))
            canvas.alpha_composite(_round_corners(logo, 11), (x, y))
        else:
            canvas.alpha_composite(_rounded_gradient_layer(
                canvas.size,
                (x, y, x + side, y + side),
                11,
                [(0.0, self.ACCENT), (1.0, self.ACCENT_SECONDARY)],
            ))
            mono = (brand[:2] or "AD").upper()
            font = _get_font(17, weight="extrabold")
            draw.text(
                (x + 9, _center_text_y(draw, mono, font, y, side)),
                mono,
                font=font,
                fill=(8, 20, 20, 255),
            )

        label = brand.upper()
        if len(label) > 26:
            label = label[:24] + "…"
        label_x = x + side + 14
        draw.text((label_x, y + 3), label, font=_get_font(18, weight="bold"), fill=self.TEXT)
        _tracked_text(
            draw,
            (label_x, y + 28),
            "ANIME NETWORK",
            _get_font(9, weight="semibold"),
            (155, 178, 181, 255),
            tracking=2,
        )

    def generate(
        self,
        title: str,
        episode_info: str = "",
        quality: str = "720p",
        audio: str = "Hindi Dub",
        poster_path: str = "",
        output_path: str = "",
        bot_username: str = "AnimeDekhoBot",
        is_movie: bool = False,
        brand_username: str = "",
        logo_path: str = "",
        synopsis: str = "",
    ) -> str | None:
        try:
            width, height = CANVAS_WIDTH, CANVAS_HEIGHT
            clean_title = _clean_text(title)
            seed = sum((index + 1) * ord(char) for index, char in enumerate(clean_title.casefold()))
            art = _resolve_poster_image(poster_path)
            canvas = self._background(art, seed)
            poster_box = self._poster(canvas, art)
            brand = (brand_username or bot_username or "AnimeDekhoBot").lstrip("@").strip()
            handle = f"@{brand}" if brand else "@AnimeDekhoBot"
            self._brand(canvas, brand, logo_path)
            draw = ImageDraw.Draw(canvas)
            x = self.RAIL_X

            # Quiet section marker and a small mint locator.
            draw.rounded_rectangle((x, 132, x + 5, 148), radius=2, fill=self.ACCENT)
            eyebrow = "MOVIE PREMIERE" if is_movie else "ANIME SERIES"
            _tracked_text(draw, (x + 17, 130), eyebrow, _get_font(13, weight="semibold"), self.ACCENT, 2)

            # Solid white display type stays crisp at Telegram's small preview size.
            title_lines, title_font, line_height = _wrap_and_fit_title(
                draw,
                clean_title.upper(),
                self.RAIL_W,
                self.TITLE_BASE_SIZE,
                self.TITLE_MIN_SIZE,
                3,
            )
            text_y = 169
            for line in title_lines:
                draw.text((x, text_y), line, font=title_font, fill=self.TEXT)
                text_y += line_height
            draw.rounded_rectangle((x, text_y + 9, x + 58, text_y + 12), radius=2, fill=self.ACCENT)

            # Episode metadata is inline rather than a second heavy glass panel.
            episode_line = _clean_text(episode_info).upper() or (
                "FEATURE FILM" if is_movie else "COMPLETE SERIES"
            )
            text_y += 40
            meta_font = _get_font(self.EPISODE_COUNT_SIZE, weight="semibold")
            parts = re.split(r"\s*[·•]\s*", episode_line, maxsplit=1)
            meta_x = x
            if len(parts) == 2:
                first, second = parts
                draw.text((meta_x, text_y), first, font=meta_font, fill=self.MUTED)
                meta_x += _text_width(draw, first, meta_font) + 17
                draw.ellipse((meta_x - 9, text_y + 11, meta_x - 5, text_y + 15), fill=self.ACCENT)
                draw.text((meta_x + 5, text_y - 2), second, font=meta_font, fill=self.ACCENT)
            else:
                draw.text((x, text_y), episode_line, font=meta_font, fill=self.ACCENT)

            text_y += 39
            audio_font = _get_font(14, weight="medium")
            _tracked_text(draw, (x, text_y), _format_audio_tag(audio), audio_font, self.MUTED, 1)

            # Three-line synopsis, omitted only if an unusually long title needs
            # the vertical space. The watch action is always kept unobstructed.
            clean_synopsis = _clean_text(html.unescape(re.sub(r"<[^>]+>", " ", str(synopsis or ""))))
            text_y += 36
            cta_y = height - 88
            if clean_synopsis and text_y + 78 < cta_y:
                _tracked_text(draw, (x, text_y), "STORYLINE", _get_font(10, weight="bold"), self.MUTED, 2)
                text_y += 23
                synopsis_font = _get_font(16, weight="regular")
                for line in _wrap_lines(draw, clean_synopsis, synopsis_font, self.RAIL_W - 12, self.SYNOPSIS_MAX_LINES):
                    draw.text((x, text_y), line, font=synopsis_font, fill=(211, 220, 224, 255))
                    text_y += 25

            # A compact action remains visually subordinate to title and artwork.
            cta = "WATCH NOW"
            cta_font = _get_font(16, weight="extrabold")
            cta_width = _text_width(draw, cta, cta_font) + 67
            canvas.alpha_composite(_rounded_gradient_layer(
                canvas.size,
                (x, cta_y, x + cta_width, cta_y + 44),
                12,
                [(0.0, self.ACCENT), (1.0, self.ACCENT_SECONDARY)],
            ))
            draw.polygon(
                [(x + 17, cta_y + 14), (x + 17, cta_y + 30), (x + 29, cta_y + 22)],
                fill=(7, 20, 19, 255),
            )
            draw.text(
                (x + 39, _center_text_y(draw, cta, cta_font, cta_y, 44)),
                cta,
                font=cta_font,
                fill=(7, 20, 19, 255),
            )

            # Quality badge sits on the poster instead of duplicating metadata.
            if poster_box:
                px, py, pw, _ = poster_box
                tag = _quality_tag(quality)
                tag_font = _get_font(15, weight="bold")
                tag_width = _text_width(draw, tag, tag_font) + 28
                tag_x, tag_y = px + pw - tag_width - 17, py + 17
                canvas.alpha_composite(_rounded_gradient_layer(
                    canvas.size,
                    (tag_x, tag_y, tag_x + tag_width, tag_y + 34),
                    9,
                    [(0.0, (4, 13, 18, 224)), (1.0, (13, 28, 29, 218))],
                ))
                draw.rounded_rectangle(
                    (tag_x, tag_y, tag_x + tag_width, tag_y + 34),
                    radius=9,
                    outline=(211, 244, 191, 110),
                    width=1,
                )
                draw.text((tag_x + 14, tag_y + 7), tag, font=tag_font, fill=self.TEXT)

            # The handle is a simple watermark, not another competing panel.
            wm = handle.upper()
            wm_font = _get_font(14, weight="bold")
            while len(wm) > 8 and _text_width(draw, wm, wm_font) > 285:
                wm = wm[:-2].rstrip() + "…"
            wm_width = _text_width(draw, wm, wm_font)
            wm_x, wm_y = width - 42 - wm_width, height - 43
            draw.text((wm_x + 1, wm_y + 1), wm, font=wm_font, fill=(0, 0, 0, 180))
            draw.text((wm_x, wm_y), wm, font=wm_font, fill=self.ACCENT)

            return _save_optimized_jpeg(canvas, output_path)
        except Exception as exc:
            log.error("StreamingCardTemplate generation error: %s", exc, exc_info=True)
            return None


# ═══════════════════════════════════════════════════════════════════════════
#  Cinematic hero card — full-bleed key art, Netflix tradition
# ═══════════════════════════════════════════════════════════════════════════

@register_template("streaming")
class NetflixHeroTemplate(BaseThumbnailTemplate):
    """Full-bleed cinematic key art with a dark left rail and crimson accents.

    The poster covers the entire 1280×720 canvas. A multi-stop horizontal
    gradient guarantees legible title typography without boxing the artwork
    into a floating card, and a crimson accent marks the eyebrow, the meta
    separator and the quality chip.
    """

    name = "streaming"
    display_name = "Cinema Hero"
    description = "Full-bleed artwork, dark cinematic rail, bold white display type."

    ACCENT = (229, 9, 20, 255)          # crimson
    ACCENT_DEEP = (166, 5, 14, 255)     # deep crimson
    INK = (8, 8, 10, 255)               # near-black
    TEXT = (255, 255, 255, 255)
    MUTED = (196, 199, 205, 255)
    BODY = (222, 226, 232, 255)
    SUBTLE = (176, 180, 187, 255)

    RAIL_X = 72
    RAIL_RIGHT_PADDING = 48
    RAIL_W = 648
    TITLE_BASE_SIZE = 64
    TITLE_MIN_SIZE = 38
    SYNOPSIS_MAX_LINES = 3
    TITLE_TOP = 190
    EYEBROW_Y = 149

    # ── Backdrop ─────────────────────────────────────────────────────────

    def _background(self, art: Image.Image | None, seed: int, soft_focus: bool = False) -> Image.Image:
        size = (CANVAS_WIDTH, CANVAS_HEIGHT)
        if art is None:
            canvas = _multi_gradient(
                size,
                [
                    (0.0, (12, 8, 10, 255)),
                    (0.5, (20, 10, 13, 255)),
                    (1.0, (9, 8, 10, 255)),
                ],
            ).convert("RGBA")
        else:
            graded = _cinematic_color_grade(art)
            canvas = _cover(graded, size, focus_y=0.30).convert("RGBA")
            if soft_focus:
                # The bundled fallback art carries baked-in lettering; blur it
                # into pure ambience so it never competes with the title rail.
                canvas = canvas.filter(ImageFilter.GaussianBlur(radius=26))
                canvas = ImageEnhance.Brightness(canvas).enhance(0.62)

        # Left rail: near-opaque at the copy edge, fully clear over the artwork.
        canvas.alpha_composite(_multi_gradient(
            size,
            [
                (0.00, (5, 5, 7, 254)),
                (0.28, (5, 5, 7, 248)),
                (0.44, (5, 5, 7, 224)),
                (0.58, (5, 5, 7, 150)),
                (0.76, (5, 5, 7, 26)),
                (1.00, (5, 5, 7, 70)),
            ],
        ))
        # Vertical falloff keeps the lower CTA legible over bright artwork.
        canvas.alpha_composite(_multi_gradient(
            size,
            [(0.0, (4, 4, 6, 44)), (0.52, (4, 4, 6, 0)), (1.0, (4, 4, 6, 176))],
            horizontal=False,
        ))
        canvas.alpha_composite(_radial_glow(size, (150, 690), 400, (229, 9, 20), 22))
        canvas.alpha_composite(_build_edge_vignette(size, max_alpha=64))
        return _apply_film_grain(canvas, seed).convert("RGBA")

    # ── Brand lockup ─────────────────────────────────────────────────────

    def _brand(self, canvas: Image.Image, brand: str, logo_path: str) -> None:
        draw = ImageDraw.Draw(canvas)
        x, y, side = self.RAIL_X, 44, 44

        logo = _load_logo_image(logo_path)
        if logo is not None:
            canvas.alpha_composite(_round_corners(_cover(logo, (side, side)), 10), (x, y))
        else:
            canvas.alpha_composite(_rounded_gradient_layer(
                canvas.size,
                (x, y, x + side, y + side),
                10,
                [(0.0, self.ACCENT), (1.0, self.ACCENT_DEEP)],
            ))
            mono = (brand[:2] or "AD").upper()
            font = _get_font(18, weight="extrabold")
            draw.text(
                (x + 10, _center_text_y(draw, mono, font, y, side)),
                mono,
                font=font,
                fill=self.TEXT,
            )

        label = brand.upper()
        if len(label) > 26:
            label = label[:24] + "…"
        label_x = x + side + 14
        draw.text((label_x, y + 3), label, font=_get_font(19, weight="bold"), fill=self.TEXT)
        _tracked_text(
            draw,
            (label_x, y + 30),
            "ANIME NETWORK",
            _get_font(9, weight="semibold"),
            self.SUBTLE,
            tracking=2,
        )

    # ── Composition ──────────────────────────────────────────────────────

    def generate(
        self,
        title: str,
        episode_info: str = "",
        quality: str = "720p",
        audio: str = "Hindi Dub",
        poster_path: str = "",
        output_path: str = "",
        bot_username: str = "AnimeDekhoBot",
        is_movie: bool = False,
        brand_username: str = "",
        logo_path: str = "",
        synopsis: str = "",
    ) -> str | None:
        try:
            width, height = CANVAS_WIDTH, CANVAS_HEIGHT
            clean_title = _clean_text(title)
            seed = sum((index + 1) * ord(char) for index, char in enumerate(clean_title.casefold()))
            art = _resolve_poster_image(poster_path)
            has_real_art = bool(poster_path) and os.path.exists(str(poster_path))
            canvas = self._background(art, seed, soft_focus=not has_real_art)

            brand = (brand_username or bot_username or "AnimeDekhoBot").lstrip("@").strip()
            handle = f"@{brand}" if brand else "@AnimeDekhoBot"
            self._brand(canvas, brand, logo_path)

            draw = ImageDraw.Draw(canvas)
            x = self.RAIL_X

            # Eyebrow — a crimson tick plus tracked caps.
            draw.rounded_rectangle(
                (x, self.EYEBROW_Y, x + 5, self.EYEBROW_Y + 19),
                radius=2,
                fill=self.ACCENT,
            )
            eyebrow = "MOVIE PREMIERE" if is_movie else "ANIME SERIES"
            _tracked_text(
                draw,
                (x + 17, self.EYEBROW_Y - 1),
                eyebrow,
                _get_font(13, weight="semibold"),
                self.ACCENT,
                2,
            )

            # Display title — pure white, ExtraBold, auto-fit to three lines.
            title_lines, title_font, line_height = _wrap_and_fit_title(
                draw,
                clean_title.upper(),
                self.RAIL_W,
                self.TITLE_BASE_SIZE,
                self.TITLE_MIN_SIZE,
                3,
            )
            text_y = self.TITLE_TOP
            for line in title_lines:
                draw.text((x, text_y), line, font=title_font, fill=self.TEXT)
                text_y += line_height

            # A short crimson rule anchors the title block.
            draw.rounded_rectangle((x, text_y + 15, x + 58, text_y + 19), radius=2, fill=self.ACCENT)

            # Metadata — season/episodes split around a crimson dot.
            episode_line = _clean_text(episode_info).upper() or (
                "FEATURE FILM" if is_movie else "COMPLETE SERIES"
            )
            text_y += 46
            meta_font = _get_font(21, weight="semibold")
            parts = re.split(r"\s*[·•]\s*", episode_line, maxsplit=1)
            if len(parts) == 2:
                first, second = parts
                draw.text((x, text_y), first, font=meta_font, fill=self.TEXT)
                meta_x = x + _text_width(draw, first, meta_font) + 16
                draw.ellipse((meta_x - 8, text_y + 11, meta_x - 3, text_y + 16), fill=self.ACCENT)
                draw.text((meta_x + 8, text_y), second, font=meta_font, fill=self.ACCENT)
            else:
                draw.text((x, text_y), episode_line, font=meta_font, fill=self.TEXT)

            # Audio track, tracked and muted.
            text_y += 36
            _tracked_text(
                draw,
                (x, text_y),
                _format_audio_tag(audio),
                _get_font(14, weight="medium"),
                self.MUTED,
                1,
            )

            # Optional three-line synopsis, never crowding the call to action.
            clean_synopsis = _clean_text(
                html.unescape(re.sub(r"<[^>]+>", " ", str(synopsis or "")))
            )
            text_y += 34
            cta_y = height - 96
            if clean_synopsis and text_y + 60 < cta_y:
                synopsis_font = _get_font(17, weight="regular")
                for line in _wrap_lines(
                    draw,
                    clean_synopsis,
                    synopsis_font,
                    self.RAIL_W - 24,
                    self.SYNOPSIS_MAX_LINES,
                ):
                    draw.text((x, text_y), line, font=synopsis_font, fill=self.BODY)
                    text_y += 26

            # Netflix-style white pill with a black play glyph.
            cta = "WATCH NOW"
            cta_font = _get_font(16, weight="extrabold")
            cta_width = _text_width(draw, cta, cta_font) + 78
            draw.rounded_rectangle(
                (x, cta_y, x + cta_width, cta_y + 48),
                radius=6,
                fill=(255, 255, 255, 255),
            )
            draw.polygon(
                [(x + 21, cta_y + 15), (x + 21, cta_y + 33), (x + 35, cta_y + 24)],
                fill=self.INK,
            )
            draw.text(
                (x + 47, _center_text_y(draw, cta, cta_font, cta_y, 48)),
                cta,
                font=cta_font,
                fill=self.INK,
            )

            # Crimson quality chip, top-right over the key art.
            tag = _quality_tag(quality)
            tag_font = _get_font(15, weight="bold")
            tag_width = _text_width(draw, tag, tag_font) + 30
            tag_x, tag_y = width - 40 - tag_width, 40
            draw.rounded_rectangle(
                (tag_x, tag_y, tag_x + tag_width, tag_y + 34),
                radius=6,
                fill=self.ACCENT,
            )
            draw.text((tag_x + 15, tag_y + 7), tag, font=tag_font, fill=self.TEXT)

            # Quiet handle watermark.
            wm = handle.upper()
            wm_font = _get_font(14, weight="bold")
            while len(wm) > 8 and _text_width(draw, wm, wm_font) > 285:
                wm = wm[:-2].rstrip() + "…"
            wm_width = _text_width(draw, wm, wm_font)
            wm_x, wm_y = width - 42 - wm_width, height - 42
            draw.text((wm_x + 1, wm_y + 1), wm, font=wm_font, fill=(0, 0, 0, 190))
            draw.text((wm_x, wm_y), wm, font=wm_font, fill=(255, 255, 255, 212))

            return _save_optimized_jpeg(canvas, output_path)
        except Exception as exc:
            log.error("NetflixHeroTemplate generation error: %s", exc, exc_info=True)
            return None


# ── Public API ───────────────────────────────────────────────────────────────


def list_available_templates() -> list[str]:
    return list(TEMPLATES.keys())


DEFAULT_TEMPLATE = "streaming"


def get_template(name: str = "", is_movie: bool = False, random_mode: bool = False) -> BaseThumbnailTemplate:
    """Resolve current and historical configuration names to the one card style."""
    del is_movie
    if random_mode or (name and name.lower() == "random"):
        return TEMPLATES.get(random.choice(list(TEMPLATES)), StreamingCardTemplate)()
    key = name.lower().strip() if name else ""
    return TEMPLATES.get(key, TEMPLATES[DEFAULT_TEMPLATE])()


def generate_auto_thumbnail(
    title: str,
    episode_info: str = "",
    quality: str = "720p",
    audio: str = "Hindi Dub",
    poster_path: str = "",
    output_path: str = "",
    bot_username: str = "AnimeDekhoBot",
    template_name: str | None = None,
    is_movie: bool = False,
    brand_username: str = "",
    logo_path: str = "",
    synopsis: str = "",
) -> str | None:
    """Generate a branded 1280×720 album card using existing configuration."""
    try:
        if not output_path:
            output_path = os.path.join(
                gettempdir(),
                f"thumb_auto_{os.getpid()}_{int(os.times().elapsed * 1000)}_{random.randint(100, 999)}.jpg",
            )
        resolved_name = template_name
        random_mode = False
        if not resolved_name:
            try:
                from config import Config
                resolved_name = getattr(Config, "THUMB_TEMPLATE", DEFAULT_TEMPLATE)
                random_mode = getattr(Config, "RANDOM_THUMB_TEMPLATE", False)
            except Exception:
                resolved_name = DEFAULT_TEMPLATE
        if not brand_username or not logo_path:
            try:
                from config import Config
                brand_username = brand_username or str(getattr(Config, "THUMB_BRAND_USERNAME", "") or "")
                logo_path = logo_path or str(getattr(Config, "THUMB_BRAND_LOGO", "") or "")
            except Exception:
                pass

        template = get_template(resolved_name or DEFAULT_TEMPLATE, is_movie, random_mode)
        log.info("Generating auto-thumbnail for '%s' using '%s'", title, template.name)
        return template.generate(
            title=title,
            episode_info=episode_info,
            quality=quality,
            audio=audio,
            poster_path=poster_path,
            output_path=output_path,
            bot_username=bot_username,
            is_movie=is_movie,
            brand_username=brand_username,
            logo_path=logo_path,
            synopsis=synopsis,
        )
    except Exception as exc:
        log.error("Failed generating auto thumbnail: %s", exc, exc_info=True)
        return None


def generate_thumbnail(
    title: str,
    episode_info: str = "",
    quality: str = "720p",
    audio: str = "Hindi Dub",
    poster_path: str = "",
    output_path: str = "",
    bot_username: str = "AnimeDekhoBot",
    template: str | None = None,
    template_name: str | None = None,
    is_movie: bool = False,
    season: int = 1,
    episode: int = 1,
    **kwargs,
) -> str | None:
    """Compatibility wrapper used by the library and upload pipeline."""
    if not episode_info and not is_movie:
        episode_info = f"S{season:02d} E{episode:02d}"
    return generate_auto_thumbnail(
        title=title,
        episode_info=episode_info,
        quality=quality,
        audio=audio,
        poster_path=poster_path,
        output_path=output_path,
        bot_username=bot_username,
        template_name=template or template_name,
        is_movie=is_movie,
        synopsis=str(kwargs.get("synopsis") or ""),
        **{key: kwargs[key] for key in ("brand_username", "logo_path") if key in kwargs},
    )
