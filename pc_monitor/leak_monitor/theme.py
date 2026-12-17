"""Оформление окна: палитра, шрифты и сглаженные скруглённые фигуры (рисуются через Pillow).

Tk сам рисует только угловатые фигуры без сглаживания, поэтому карточки, кнопки-«таблетки»,
плитки этажей и маркеры датчиков рендерятся в картинки RGBA и кладутся на Canvas.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageTk

# ---------- палитра ----------

APP_BG = "#eef2f7"
CARD_BG = "#ffffff"
TEXT = "#0f172a"
TEXT_MUTED = "#64748b"
TEXT_FAINT = "#94a3b8"
BORDER = "#e2e8f0"
ACCENT = "#2563eb"
ACCENT_SOFT = "#dbeafe"

GREEN = "#16a34a"
GREEN_SOFT = "#dcfce7"
GREEN_TEXT = "#166534"
RED = "#ef4444"
RED_DARK = "#dc2626"
RED_SOFT = "#fee2e2"
AMBER = "#f59e0b"
AMBER_DARK = "#d97706"
AMBER_SOFT = "#fef3c7"
SLATE = "#94a3b8"
SLATE_SOFT = "#e2e8f0"
YELLOW = "#facc15"

FONT = "Segoe UI"
FONT_BOLD = "Segoe UI Semibold"

SHADOW_COLOR = "#0f172a"


@dataclass(frozen=True)
class Palette:
    """Цвета одной темы окна (тёмной или светлой)."""

    name: str
    app_bg: str  # фон окна
    header_bg: str  # шапка
    panel: str  # карточки
    panel_border: str
    panel_shadow: bool  # мягкая тень под карточками (только в светлой теме)
    plan_bg: str  # фон под планом этажа
    plan_lines: str  # цвет линий плана
    text: str
    muted: str
    faint: str
    chip: str  # фон серых «таблеток» в шапке
    row: str  # строка этажа в списке
    row_border: str
    select: str  # рамка выбранного этажа
    ok_bg: str
    ok_border: str
    ok_text: str
    leak_bg: str
    leak_border: str
    leak_text: str
    off_bg: str
    off_border: str
    off_text: str
    na_bg: str
    na_border: str
    label_bg: str  # подпись датчика на плане
    label_border: str
    leak_label_bg: str
    leak_label_text: str
    marker_rim: str
    scrollbar: str
    log_alarm_bg: str
    log_good_bg: str
    button_bg: str
    button_hover: str


DARK = Palette(
    name="dark",
    app_bg="#0a101c",
    header_bg="#0d1524",
    panel="#111a2a",
    panel_border="#1e2a3e",
    panel_shadow=False,
    plan_bg="#0d1524",
    plan_lines="#94b2ce",
    text="#e6edf6",
    muted="#8ea0b8",
    faint="#5b6b82",
    chip="#16223a",
    row="#152036",
    row_border="#1e2a3e",
    select="#3b82f6",
    ok_bg="#10261f",
    ok_border="#1f5a3a",
    ok_text="#4ade80",
    leak_bg="#3a1218",
    leak_border="#9f2a33",
    leak_text="#f87171",
    off_bg="#2c2310",
    off_border="#7a5a12",
    off_text="#fbbf24",
    na_bg="#141d2d",
    na_border="#26324a",
    label_bg="#1b2638",
    label_border="#2d3a52",
    leak_label_bg="#3a1218",
    leak_label_text="#fecaca",
    marker_rim="#0d1524",
    scrollbar="#2d3a52",
    log_alarm_bg="#2a1218",
    log_good_bg="#0f2219",
    button_bg="#16223a",
    button_hover="#1f2e4a",
)

LIGHT = Palette(
    name="light",
    app_bg="#eef2f7",
    header_bg="#ffffff",
    panel="#ffffff",
    panel_border="#e2e8f0",
    panel_shadow=True,
    plan_bg="#fbfcfe",
    plan_lines="#1e293b",
    text="#0f172a",
    muted="#5b6b80",
    faint="#94a3b8",
    chip="#f1f5f9",
    row="#f8fafc",
    row_border="#e2e8f0",
    select="#2563eb",
    ok_bg="#f0fdf4",
    ok_border="#bbf7d0",
    ok_text="#15803d",
    leak_bg="#fef2f2",
    leak_border="#fca5a5",
    leak_text="#dc2626",
    off_bg="#fffbeb",
    off_border="#fcd34d",
    off_text="#b45309",
    na_bg="#f8fafc",
    na_border="#e2e8f0",
    label_bg="#ffffff",
    label_border="#e2e8f0",
    leak_label_bg="#fee2e2",
    leak_label_text="#b91c1c",
    marker_rim="#ffffff",
    scrollbar="#cbd5e1",
    log_alarm_bg="#fef2f2",
    log_good_bg="#f0fdf4",
    button_bg="#f1f5f9",
    button_hover="#e2e8f0",
)

PALETTES = {palette.name: palette for palette in (DARK, LIGHT)}


def tinted_lines(gray: Image.Image, color: str, background: str) -> Image.Image:
    """План этажа в цветах темы: тёмные линии исходника → color, белое → background."""
    alpha = gray.point(lambda value: 255 - value)
    lines = Image.new("RGB", gray.size, ImageColor.getrgb(color)[:3])
    result = Image.new("RGB", gray.size, ImageColor.getrgb(background)[:3])
    result.paste(lines, (0, 0), alpha)
    return result


SUPERSAMPLE = 4
LARGE_IMAGE_PIXELS = 300_000  # для больших карточек хватит двукратного сглаживания


def rounded_box(
    width: int,
    height: int,
    radius: int,
    fill: str,
    *,
    outline: str | None = None,
    outline_width: int = 0,
    shadow: int = 0,
    shadow_color: str = SHADOW_COLOR,
    shadow_alpha: int = 38,
    shadow_offset: int = 3,
) -> Image.Image:
    """Скруглённый прямоугольник со сглаженными краями и мягкой тенью вокруг (поле shadow с каждой стороны)."""
    width, height = max(width, 1), max(height, 1)
    radius = min(radius, width // 2, height // 2)
    image = Image.new("RGBA", (width + 2 * shadow, height + 2 * shadow), (0, 0, 0, 0))
    if shadow:
        layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
        red, green, blue = ImageColor.getrgb(shadow_color)[:3]
        ImageDraw.Draw(layer).rounded_rectangle(
            (shadow, shadow + shadow_offset, shadow + width - 1, shadow + height - 1 + shadow_offset),
            radius,
            fill=(red, green, blue, shadow_alpha),
        )
        image = layer.filter(ImageFilter.GaussianBlur(shadow / 2))

    scale = 2 if width * height > LARGE_IMAGE_PIXELS else SUPERSAMPLE
    shape = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(shape)
    box = (0, 0, width * scale - 1, height * scale - 1)
    if outline and outline_width:
        draw.rounded_rectangle(box, radius * scale, fill=outline)
        inset = outline_width * scale
        inner = (inset, inset, box[2] - inset, box[3] - inset)
        draw.rounded_rectangle(inner, max(radius * scale - inset, 0), fill=fill)
    else:
        draw.rounded_rectangle(box, radius * scale, fill=fill)
    shape = shape.resize((width, height), Image.Resampling.LANCZOS)
    image.alpha_composite(shape, (shadow, shadow))
    return image


def droplet_logo(size: int, color: str = ACCENT) -> Image.Image:
    """Значок программы: синий скруглённый квадрат с белой каплей."""
    scale = SUPERSAMPLE
    big = size * scale
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, big - 1, big - 1), big // 3, fill=color)
    center_x, drop_r = big / 2, big * 0.2
    bottom_y = big * 0.62
    draw.ellipse((center_x - drop_r, bottom_y - drop_r, center_x + drop_r, bottom_y + drop_r), fill="white")
    shoulder_y = bottom_y - drop_r * 0.3
    tip = (center_x, big * 0.18)
    left, right = (center_x - drop_r * 0.95, shoulder_y), (center_x + drop_r * 0.95, shoulder_y)
    draw.polygon([tip, left, right], fill="white")
    return image.resize((size, size), Image.Resampling.LANCZOS)


class ImageCache:
    """Готовые картинки Tk для повторяющихся фигур (плитки, маркеры, подписи).

    Ссылки держим всё время работы: если PhotoImage удалить, картинка пропадёт с холста.
    """

    def __init__(self) -> None:
        self._items: dict[tuple, ImageTk.PhotoImage] = {}

    def box(self, width: int, height: int, radius: int, fill: str, **options: object) -> ImageTk.PhotoImage:
        key = (width, height, radius, fill, tuple(sorted(options.items())))
        image = self._items.get(key)
        if image is None:
            image = ImageTk.PhotoImage(rounded_box(width, height, radius, fill, **options))  # type: ignore[arg-type]
            self._items[key] = image
        return image
