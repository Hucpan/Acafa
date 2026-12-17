"""Всплывающее окно тревоги: тёмная скруглённая карточка поверх программы.

Сверху градиентная полоса и статус «התראה פעילה» со временем, под ним красный кружок с каплей,
от которого расходятся волны. Ниже — «נזילת מים», крупно номер этажа, плашка с названием датчика
и две кнопки: «אישור והשתקה» (заглушить) и «פתיחה במפה» (показать этаж на карте).

Скруглённые углы у окна Windows делаются так: окно без рамки (overrideredirect),
фон окна — «ключевой» цвет, который Windows делает прозрачным (-transparentcolor).
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import font as tkfont

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageTk

from . import theme
from .i18n import mirror_canvas, t, tr, ui
from .state import Event, EventKind
from .theme import FONT, FONT_BOLD

FONT_HEAVY = "Segoe UI Black"  # только для цифр: в нём нет иврита
FONT_TITLE = ("Segoe UI", 36, "bold")
ICON_FONT = "Segoe MDL2 Assets"
ICON_MUTE = "\ue74f"  # значок «звук выключен»
ICON_MAP = "\ue826"  # значок «карта»

WIDTH = 600
HEIGHT = 790
RADIUS = 30
BORDER_WIDTH = 1
TOP_BAR_HEIGHT = 6
SIDE_PADDING = 44
SUPERSAMPLE = 2

STATUS_Y = 58
ICON_CENTER_Y = 168
ICON_RADIUS = 42
TITLE_Y = 262
SUBTITLE_Y = 314
FLOOR_BOX = (WIDTH // 2 - 172, 352, WIDTH // 2 + 172, 556)
SENSOR_BOX = (SIDE_PADDING + 4, 584, WIDTH - SIDE_PADDING - 4, 662)
BUTTON_TOP = 690
BUTTON_HEIGHT = 70
BUTTON_GAP = 16
BUTTON_GLOW = 14
BUTTON_FONT_SIZE = 17
BUTTON_MIN_FONT_SIZE = 11
BUTTON_ICON_ROOM = 44  # значок и отступы вокруг надписи

# волны вокруг значка
RIPPLE_FRAMES = 36
RIPPLE_INTERVAL_MS = 45
RIPPLE_WAVES = 2
RIPPLE_MAX_RADIUS = 104
RIPPLE_REGION = 2 * (RIPPLE_MAX_RADIUS + 12)

# цвета тёмной карточки


@dataclass(frozen=True)
class PopupColors:
    """Цвета окна тревоги для тёмной и светлой темы программы."""

    card_top: str
    card_bottom: str
    card_border: str
    text: str
    soft: str
    dim: str
    sensor_fill: str
    map_colors: tuple[str, str]
    map_hover: tuple[str, str]
    map_border: str
    map_glow: int
    map_text: str
    edge_bg: str  # цвет фона программы — с ним смешиваем край скруглённых углов


DARK_COLORS = PopupColors(
    card_top="#182234",
    card_bottom="#111a2a",
    card_border="#2d3a52",
    text="#f8fafc",
    soft="#9aabc2",
    dim="#5b6b82",
    sensor_fill="#16223a",
    map_colors=("#2e2710", "#4a3a17"),
    map_hover=("#3a3112", "#5c4818"),
    map_border="#a16207",
    map_glow=50,
    map_text="#fbbf24",
    edge_bg=theme.DARK.app_bg,
)
LIGHT_COLORS = PopupColors(
    card_top="#ffffff",
    card_bottom="#f8fafc",
    card_border="#e2e8f0",
    text="#0f172a",
    soft="#5b6b80",
    dim="#94a3b8",
    sensor_fill="#fef2f2",
    map_colors=("#ffffff", "#ffffff"),
    map_hover=("#f1f5f9", "#f1f5f9"),
    map_border="#cbd5e1",
    map_glow=0,
    map_text="#0f172a",
    edge_bg=theme.LIGHT.app_bg,
)
POPUP_COLORS = {"dark": DARK_COLORS, "light": LIGHT_COLORS}

# «ключевой» цвет: такие пиксели Windows не рисует — получаются прозрачные углы
TRANSPARENT_KEY = "#010203"
EDGE_ALPHA_CUTOFF = 128


@dataclass(frozen=True)
class PopupStyle:
    title: str
    color: str  # основной цвет тревоги
    color_dark: str  # второй цвет градиента
    bar_colors: tuple[str, str, str]  # полоса сверху: слева → направо
    sensor_border: str


LEAK_STYLE = PopupStyle("נזילת מים", "#ef4444", "#be123c", ("#f59e0b", "#ef4444", "#e11d48"), "#5b1f24")
OFFLINE_STYLE = PopupStyle("אין תקשורת", "#f59e0b", "#c2410c", ("#fde047", "#f59e0b", "#ea580c"), "#5b4115")
SUBTITLE = "מערכת גילוי נזילות"


def rgb(color: str) -> tuple[int, int, int]:
    return ImageColor.getrgb(color)[:3]


def mix(first: str, second: str, ratio: float) -> tuple[int, int, int]:
    a, b = rgb(first), rgb(second)
    return tuple(round(a[i] + (b[i] - a[i]) * ratio) for i in range(3))  # type: ignore[return-value]


def gradient(width: int, height: int, colors: tuple[str, ...], *, horizontal: bool) -> Image.Image:
    """Плавный градиент через несколько цветов."""
    length = width if horizontal else height
    line = Image.new("RGB", (length, 1))
    steps = len(colors) - 1
    for i in range(length):
        position = i / max(length - 1, 1) * steps
        index = min(int(position), steps - 1)
        line.putpixel((i, 0), mix(colors[index], colors[index + 1], position - index))
    if horizontal:
        return line.resize((width, height))
    return (
        line.resize((height, 1))
        .rotate(90, expand=True)
        .transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        .resize((width, height))
    )


def rounded_mask(width: int, height: int, radius: int) -> Image.Image:
    scale = SUPERSAMPLE
    mask = Image.new("L", (width * scale, height * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width * scale - 1, height * scale - 1), radius * scale, fill=255)
    return mask.resize((width, height), Image.Resampling.LANCZOS)


def rounded_panel(width: int, height: int, radius: int, fill: str, border: str, border_width: int = 1) -> Image.Image:
    return theme.rounded_box(width, height, radius, fill, outline=border, outline_width=border_width)


def glow(width: int, height: int, radius: int, color: str, blur: int, alpha: int) -> Image.Image:
    """Мягкое свечение заданной формы (для кнопок и значка)."""
    canvas = Image.new("RGBA", (width + 4 * blur, height + 4 * blur), (0, 0, 0, 0))
    red, green, blue = rgb(color)
    ImageDraw.Draw(canvas).rounded_rectangle(
        (2 * blur, 2 * blur, 2 * blur + width, 2 * blur + height), radius, fill=(red, green, blue, alpha)
    )
    return canvas.filter(ImageFilter.GaussianBlur(blur))


def render_card(style: PopupStyle, colors: PopupColors) -> Image.Image:
    """Карточка с полосой сверху и плашкой датчика; номер этажа — прямо на карточке."""
    body = gradient(WIDTH, HEIGHT, (colors.card_top, colors.card_bottom), horizontal=False).convert("RGBA")
    bar = gradient(WIDTH, TOP_BAR_HEIGHT, style.bar_colors, horizontal=True).convert("RGBA")
    body.alpha_composite(bar, (0, 0))

    left, top, right, bottom = SENSOR_BOX
    sensor_panel = rounded_panel(right - left, bottom - top, 20, colors.sensor_fill, style.sensor_border)
    body.alpha_composite(sensor_panel, (left, top))

    # рамка и скругление всей карточки
    border = Image.new("RGBA", body.size, colors.card_border)
    outer = rounded_mask(WIDTH, HEIGHT, RADIUS)
    inner = Image.new("L", body.size, 0)
    inner.paste(
        rounded_mask(WIDTH - 2 * BORDER_WIDTH, HEIGHT - 2 * BORDER_WIDTH, RADIUS - BORDER_WIDTH),
        (BORDER_WIDTH, BORDER_WIDTH),
    )
    card = Image.composite(body, border, inner)
    card.putalpha(outer)

    background = Image.new("RGBA", card.size, colors.edge_bg)
    background.alpha_composite(card)
    result = background.convert("RGB")
    # всё, что почти прозрачно, красим ключевым цветом — Windows его вырежет
    key = Image.new("RGB", card.size, TRANSPARENT_KEY)
    mask = outer.point(lambda alpha: 255 if alpha < EDGE_ALPHA_CUTOFF else 0)
    result.paste(key, (0, 0), mask)
    return result


def draw_droplet(draw: ImageDraw.ImageDraw, center: float, middle: float, size: float, width: int) -> None:
    """Контур капли: круглый низ и острый верх."""
    radius = size * 0.42
    bottom_center = middle + size * 0.18
    tip = middle - size * 0.62
    # от острия касательные к кругу; обходим круг снизу от левой точки касания до правой
    shoulder = math.degrees(math.acos(radius / (bottom_center - tip)))
    start, end = 90 + shoulder, 450 - shoulder
    ordered = [(center, tip)]
    steps = 120
    for step in range(steps + 1):
        angle = math.radians(start + (end - start) * step / steps)
        ordered.append((center + radius * math.cos(angle), bottom_center - radius * math.sin(angle)))
    ordered.append((center, tip))
    draw.line(ordered, fill="white", width=width, joint="curve")


def draw_offline_mark(draw: ImageDraw.ImageDraw, center: float, middle: float, size: float) -> None:
    bar = size * 0.09
    draw.rounded_rectangle((center - bar, middle - size * 0.5, center + bar, middle + size * 0.12), bar, fill="white")
    draw.ellipse(
        (center - bar * 1.2, middle + size * 0.28, center + bar * 1.2, middle + size * 0.28 + bar * 2.4), fill="white"
    )


def render_icon_frames(card: Image.Image, style: PopupStyle, kind: EventKind) -> list[Image.Image]:
    """Кадры анимации: кружок со значком и расходящиеся от него волны."""
    scale = SUPERSAMPLE
    region = RIPPLE_REGION
    left = WIDTH // 2 - region // 2
    top = ICON_CENTER_Y - region // 2
    base = card.crop((left, top, left + region, top + region)).convert("RGBA")
    big = region * scale
    center = big / 2
    radius = ICON_RADIUS * scale

    # постоянная часть: свечение и сам кружок
    halo = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    red, green, blue = rgb(style.color)
    ImageDraw.Draw(halo).ellipse(
        (center - radius * 1.15, center - radius * 1.15, center + radius * 1.15, center + radius * 1.15),
        fill=(red, green, blue, 110),
    )
    halo = halo.filter(ImageFilter.GaussianBlur(14 * scale))

    disc = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    disc_fill = gradient(2 * int(radius), 2 * int(radius), (style.color, style.color_dark), horizontal=False)
    disc_mask = Image.new("L", disc_fill.size, 0)
    ImageDraw.Draw(disc_mask).ellipse((0, 0, disc_fill.width - 1, disc_fill.height - 1), fill=255)
    disc.paste(disc_fill, (int(center - radius), int(center - radius)), disc_mask)
    draw = ImageDraw.Draw(disc)
    draw.ellipse(
        (center - radius, center - radius, center + radius, center + radius),
        outline=(255, 255, 255, 70),
        width=2 * scale,
    )
    if kind is EventKind.LEAK:
        draw_droplet(draw, center, center, radius * 0.62, 4 * scale)
    else:
        draw_offline_mark(draw, center, center, radius * 0.62)

    frames = []
    for frame in range(RIPPLE_FRAMES):
        layer = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ring_draw = ImageDraw.Draw(layer)
        for wave in range(RIPPLE_WAVES):
            phase = (frame / RIPPLE_FRAMES + wave / RIPPLE_WAVES) % 1.0
            ring_radius = radius + (RIPPLE_MAX_RADIUS * scale - radius) * phase
            alpha = round(200 * (1 - phase) ** 1.6)
            ring_draw.ellipse(
                (center - ring_radius, center - ring_radius, center + ring_radius, center + ring_radius),
                outline=(red, green, blue, alpha),
                width=round((3 - 1.5 * phase) * scale),
            )
        layer.alpha_composite(halo)
        layer.alpha_composite(disc)
        small = layer.resize((region, region), Image.Resampling.LANCZOS)
        image = base.copy()
        image.alpha_composite(small)
        frames.append(image.convert("RGB"))
    return frames


def render_button(
    base: Image.Image, colors: tuple[str, str], border: str, glow_color: str, glow_alpha: int
) -> Image.Image:
    """Скруглённая кнопка с градиентом и свечением под ней; base — кусок карточки под кнопкой."""
    pad = BUTTON_GLOW
    image = base.convert("RGBA")
    width, height = image.width - 2 * pad, image.height - 2 * pad
    shine = glow(width - 20, height - 16, 18, glow_color, pad // 2, glow_alpha)
    image.alpha_composite(shine, (pad + 10 - pad, pad + 14 - pad))
    fill = gradient(width, height, colors, horizontal=True).convert("RGBA")
    shape = rounded_mask(width, height, 20)
    edge = Image.new("RGBA", (width, height), border)
    inner = Image.new("L", (width, height), 0)
    inner.paste(rounded_mask(width - 2, height - 2, 19), (1, 1))
    button = Image.composite(fill, edge, inner)
    button.putalpha(shape)
    image.alpha_composite(button, (pad, pad))
    return image.convert("RGB")


def headline_event(pending: list[Event]) -> Event | None:
    """Что показать крупно: последняя протечка, а если протечек нет — последняя «нет связи»."""
    leaks = [event for event in pending if event.kind is EventKind.LEAK]
    if leaks:
        return leaks[-1]
    return pending[-1] if pending else None


class AlarmPopup:
    """Окно тревоги. Одно на программу: новые тревоги обновляют его содержимое."""

    def __init__(
        self,
        root: tk.Tk,
        on_silence: Callable[[], None],
        sensor_label: Callable[[int], str],
        on_open_map: Callable[[int], None] | None = None,
    ) -> None:
        self.root = root
        self.on_silence = on_silence
        self.on_open_map = on_open_map
        self.sensor_label = sensor_label
        self.window: tk.Toplevel | None = None
        self.canvas: tk.Canvas | None = None
        self.style = LEAK_STYLE
        self.colors = DARK_COLORS
        self.kind = EventKind.LEAK
        self.floor: int | None = None
        self._images: dict[str, object] = {}
        self._frame = 0
        self._animation: str | None = None
        self._drag_from: tuple[int, int] | None = None

    @property
    def is_open(self) -> bool:
        return self.window is not None

    def show(self, pending: list[Event], center_over: tk.Misc | None = None) -> None:
        event = headline_event(pending)
        if event is None:
            return
        if self.window is None:
            self._create(center_over)
        assert self.window is not None
        self.kind = event.kind
        self.floor = event.floor
        self.style = LEAK_STYLE if event.kind is EventKind.LEAK else OFFLINE_STYLE
        self._draw(event, extra=len(pending) - 1)
        self.window.deiconify()
        self.window.lift()
        if self._animation is None:
            self._animate()

    def set_theme(self, name: str) -> None:
        """Тема окна (dark/light). Открытое окно перерисуется при следующем show()."""
        self.colors = POPUP_COLORS.get(name, DARK_COLORS)

    def pulse(self, on: bool) -> None:
        """Мигание точки «התראה פעילה» — вызывается таймером мигания программы."""
        if self.canvas is not None:
            self.canvas.itemconfigure("status_dot", fill=self.style.color if on else self.colors.dim)

    def hide(self) -> None:
        """Убрать окно с экрана, не принимая тревогу (для «פתיחה במפה»)."""
        if self.window is not None:
            self.window.withdraw()

    def close(self) -> None:
        if self._animation is not None:
            self.root.after_cancel(self._animation)
            self._animation = None
        if self.window is not None:
            self.window.destroy()
        self.window = None
        self.canvas = None

    # ---------- построение ----------

    def _create(self, center_over: tk.Misc | None) -> None:
        window = tk.Toplevel(self.root, bg=TRANSPARENT_KEY)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.attributes("-transparentcolor", TRANSPARENT_KEY)
        canvas = tk.Canvas(window, width=WIDTH, height=HEIGHT, bg=TRANSPARENT_KEY, highlightthickness=0, bd=0)
        canvas.pack()
        # окно без рамки — двигаем его, схватив за любое место кроме кнопок
        canvas.tag_bind("drag", "<ButtonPress-1>", self._drag_start)
        canvas.tag_bind("drag", "<B1-Motion>", self._drag_move)
        self.window, self.canvas = window, canvas

        window.update_idletasks()
        if center_over is not None and center_over.winfo_width() > 1:
            x = center_over.winfo_rootx() + (center_over.winfo_width() - WIDTH) // 2
            y = center_over.winfo_rooty() + (center_over.winfo_height() - HEIGHT) // 2
        else:
            x = (window.winfo_screenwidth() - WIDTH) // 2
            y = (window.winfo_screenheight() - HEIGHT) // 2
        y = min(y, window.winfo_screenheight() - HEIGHT - 40)
        window.geometry(f"{WIDTH}x{HEIGHT}+{max(x, 0)}+{max(y, 0)}")

    def _cached(self, key: str, build: Callable[[], object]) -> object:
        if key not in self._images:
            self._images[key] = build()
        return self._images[key]

    def _card(self) -> Image.Image:
        return self._cached(
            f"card-pil:{self.style.title}:{self.colors.edge_bg}", lambda: render_card(self.style, self.colors)
        )  # type: ignore[return-value]

    def _card_photo(self) -> ImageTk.PhotoImage:
        return self._cached(f"card:{self.style.title}:{self.colors.edge_bg}", lambda: ImageTk.PhotoImage(self._card()))  # type: ignore[return-value]

    def _ripple_frames(self) -> list[ImageTk.PhotoImage]:
        def build() -> list[ImageTk.PhotoImage]:
            return [ImageTk.PhotoImage(frame) for frame in render_icon_frames(self._card(), self.style, self.kind)]

        return self._cached(f"ripple:{self.style.title}:{self.colors.edge_bg}", build)  # type: ignore[return-value]

    def _button_photo(self, name: str, hover: bool, width: int) -> ImageTk.PhotoImage:
        if name == "ack":
            colors = ("#f43f5e", "#dc2626") if hover else ("#e11d48", "#dc2626")
            if self.kind is not EventKind.LEAK:
                colors = ("#f59e0b", "#ea580c") if hover else ("#d97706", "#ea580c")
            border, shine, alpha = (
                "#fb7185" if self.kind is EventKind.LEAK else "#fdba74",
                colors[1],
                150 if hover else 110,
            )
        else:
            palette = self.colors
            colors = palette.map_hover if hover else palette.map_colors
            border, shine = palette.map_border, palette.map_border
            alpha = palette.map_glow + (40 if hover and palette.map_glow else 0)

        left = WIDTH - SIDE_PADDING - width if name == "ack" else SIDE_PADDING
        box = (
            left - BUTTON_GLOW,
            BUTTON_TOP - BUTTON_GLOW,
            left + width + BUTTON_GLOW,
            BUTTON_TOP + BUTTON_HEIGHT + BUTTON_GLOW,
        )

        def build() -> ImageTk.PhotoImage:
            return ImageTk.PhotoImage(render_button(self._card().crop(box), colors, border, shine, alpha))

        return self._cached(f"button:{name}:{hover}:{self.kind}:{width}:{self.colors.edge_bg}", build)  # type: ignore[return-value]

    def _draw(self, event: Event, *, extra: int) -> None:
        canvas = self.canvas
        assert canvas is not None
        canvas.delete("all")
        canvas.create_image(0, 0, image=self._card_photo(), anchor="nw", tags=("drag",))

        # значок с волнами — рисуем первым: его квадрат заходит под строку статуса
        canvas.create_image(
            WIDTH / 2, ICON_CENTER_Y, image=self._ripple_frames()[self._frame % RIPPLE_FRAMES], tags=("drag", "ripple")
        )

        # статус: справа мигающая точка и «התראה פעילה», слева время тревоги
        right = WIDTH - SIDE_PADDING
        canvas.create_oval(
            right - 10,
            STATUS_Y - 5,
            right,
            STATUS_Y + 5,
            fill=self.style.color,
            outline="",
            tags=("drag", "status_dot"),
        )
        status = canvas.create_text(
            right - 22,
            STATUS_Y,
            text=tr("התראה פעילה"),
            anchor="e",
            font=(FONT, 12),
            fill=self.colors.soft,
            tags=("drag",),
        )
        if extra > 0:
            more = t("ועוד אזעקה אחת") if extra == 1 else t("ועוד {extra} אזעקות", extra=extra)
            canvas.create_text(
                canvas.bbox(status)[0] - 16,
                STATUS_Y,
                text=ui(f"· {more}"),
                anchor="e",
                font=(FONT_BOLD, 12),
                fill=self.style.color,
                tags=("drag",),
            )
        canvas.create_text(
            SIDE_PADDING,
            STATUS_Y,
            text=event.timestamp.strftime("%H:%M:%S"),
            anchor="w",
            font=("Consolas", 13, "bold"),
            fill=self.colors.soft,
            tags=("drag",),
        )

        canvas.create_text(
            WIDTH / 2, TITLE_Y, text=tr(self.style.title), font=FONT_TITLE, fill=self.colors.text, tags=("drag",)
        )
        canvas.create_text(
            WIDTH / 2, SUBTITLE_Y, text=tr(SUBTITLE), font=(FONT, 14), fill=self.colors.soft, tags=("drag",)
        )

        # этаж — самым крупным
        left, top, right, bottom = FLOOR_BOX
        middle = (left + right) / 2
        canvas.create_text(
            middle, top + 34, text=tr("קומה"), font=(FONT_BOLD, 15), fill=self.colors.soft, tags=("drag",)
        )
        floor_text = str(event.floor) if event.floor is not None else "—"
        canvas.create_text(
            middle, top + 122, text=floor_text, font=(FONT_HEAVY, 92), fill=self.colors.text, tags=("drag",)
        )

        # плашка датчика: «גלאי: שירותי נשים» (или «הבקר לא עונה» при потере связи)
        if event.kind is EventKind.LEAK and event.sensor is not None:
            caption = t("גלאי:")
            place = self.sensor_label(event.sensor) or t("חיישן {number}", number=event.sensor)
        else:
            caption = t("בקר:")
            place = t("לא עונה — בדוק כבל ומתח")
        left, top, right, bottom = SENSOR_BOX
        middle_y = (top + bottom) / 2
        place_item = canvas.create_text(
            WIDTH / 2 - 40, middle_y, text=ui(place), font=(FONT_BOLD, 21), fill=self.colors.text, tags=("drag",)
        )
        place_right = canvas.bbox(place_item)[2]
        caption_item = canvas.create_text(
            place_right + 10,
            middle_y,
            text=ui(caption),
            anchor="w",
            font=(FONT, 15),
            fill=self.colors.soft,
            tags=("drag",),
        )
        dot_x = canvas.bbox(caption_item)[2] + 14
        canvas.create_oval(
            dot_x, middle_y - 7, dot_x + 14, middle_y + 7, fill=self.style.color_dark, outline="", tags=("drag",)
        )
        # центрируем всю строку внутри плашки
        line_left = canvas.bbox(place_item)[0]
        shift = (left + right) / 2 - (line_left + dot_x + 14) / 2
        canvas.move(place_item, shift, 0)
        canvas.move(caption_item, shift, 0)
        canvas.move(canvas.find_all()[-1], shift, 0)

        # кнопки: справа «אישור והשתקה», слева «פתיחה במפה»
        button_width = (WIDTH - 2 * SIDE_PADDING - BUTTON_GAP) // 2
        self._button(
            "ack",
            WIDTH - SIDE_PADDING - button_width,
            button_width,
            t("אישור והשתקה"),
            ICON_MUTE,
            "#ffffff",
            self.on_silence,
        )
        if self.on_open_map is not None:
            self._button(
                "map", SIDE_PADDING, button_width, t("פתיחה במפה"), ICON_MAP, self.colors.map_text, self._open_map
            )
        mirror_canvas(canvas, WIDTH)  # в английском и русском — зеркально

    def _button(
        self, name: str, left: int, width: int, text: str, icon: str, text_color: str, command: Callable[[], None]
    ) -> None:
        canvas = self.canvas
        assert canvas is not None
        tag = f"button_{name}"
        middle_x = left + width / 2
        middle_y = BUTTON_TOP + BUTTON_HEIGHT / 2
        canvas.create_image(
            left - BUTTON_GLOW,
            BUTTON_TOP - BUTTON_GLOW,
            image=self._button_photo(name, False, width),
            anchor="nw",
            tags=(tag, f"{tag}_bg"),
        )
        size = BUTTON_FONT_SIZE
        while (
            size > BUTTON_MIN_FONT_SIZE
            and tkfont.Font(family=FONT_BOLD, size=size).measure(text) > width - 2 * BUTTON_ICON_ROOM
        ):
            size -= 1  # длинная надпись (русский) — шрифт чуть меньше, чтобы влезла в кнопку
        label = canvas.create_text(
            middle_x - 14, middle_y, text=ui(text), font=(FONT_BOLD, size), fill=text_color, tags=(tag,)
        )
        icon_x = canvas.bbox(label)[2] + 18
        canvas.create_text(icon_x, middle_y + 1, text=icon, font=(ICON_FONT, 16), fill=text_color, tags=(tag,))

        def set_hover(hover: bool) -> None:
            canvas.itemconfigure(f"{tag}_bg", image=self._button_photo(name, hover, width))
            canvas.configure(cursor="hand2" if hover else "")

        canvas.tag_bind(tag, "<Enter>", lambda _e: set_hover(True))
        canvas.tag_bind(tag, "<Leave>", lambda _e: set_hover(False))
        canvas.tag_bind(tag, "<ButtonRelease-1>", lambda _e: command())

    def _open_map(self) -> None:
        if self.on_open_map is not None and self.floor is not None:
            self.hide()
            self.on_open_map(self.floor)

    def _animate(self) -> None:
        self._animation = None
        if self.canvas is None:
            return
        self._frame = (self._frame + 1) % RIPPLE_FRAMES
        self.canvas.itemconfigure("ripple", image=self._ripple_frames()[self._frame])
        self._animation = self.root.after(RIPPLE_INTERVAL_MS, self._animate)

    # ---------- перетаскивание ----------

    def _drag_start(self, event: tk.Event) -> None:
        self._drag_from = (event.x_root, event.y_root)

    def _drag_move(self, event: tk.Event) -> None:
        if self.window is None or self._drag_from is None:
            return
        dx, dy = event.x_root - self._drag_from[0], event.y_root - self._drag_from[1]
        self._drag_from = (event.x_root, event.y_root)
        self.window.geometry(f"+{self.window.winfo_x() + dx}+{self.window.winfo_y() + dy}")
