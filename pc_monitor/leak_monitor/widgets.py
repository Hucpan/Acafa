"""Современные виджеты поверх tkinter: карточка с тенью и овальная кнопка-«таблетка»."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import font as tkfont

from PIL import ImageTk

from . import theme

CARD_RADIUS = 18
CARD_SHADOW = 12
CARD_PADDING = 16
RELAYOUT_DELAY_MS = 60


class Card(tk.Canvas):
    """Белая карточка со скруглёнными углами и мягкой тенью. Содержимое кладётся в `body`."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        padding: int = CARD_PADDING,
        palette: theme.Palette = theme.LIGHT,
        **kwargs: object,
    ) -> None:
        super().__init__(parent, bg=palette.app_bg, highlightthickness=0, bd=0, **kwargs)
        self.padding = padding
        self.palette = palette
        self.body = tk.Frame(self, bg=palette.panel)
        self._window = self.create_window(0, 0, window=self.body, anchor="nw")
        self._background: ImageTk.PhotoImage | None = None
        self._job: str | None = None
        self.bind("<Configure>", self._schedule_layout)

    def _schedule_layout(self, _event: tk.Event) -> None:
        if self._job is not None:
            self.after_cancel(self._job)
        self._job = self.after(RELAYOUT_DELAY_MS, self._layout)

    def _layout(self) -> None:
        self._job = None
        width, height = self.winfo_width(), self.winfo_height()
        inner_w, inner_h = width - 2 * CARD_SHADOW, height - 2 * CARD_SHADOW
        if inner_w < 10 or inner_h < 10:
            return
        palette = self.palette
        image = theme.rounded_box(
            inner_w,
            inner_h,
            CARD_RADIUS,
            palette.panel,
            outline=palette.panel_border,
            outline_width=1,
            shadow=CARD_SHADOW,
            shadow_alpha=28 if palette.panel_shadow else 0,
        )
        self._background = ImageTk.PhotoImage(image)
        self.delete("background")
        self.create_image(0, 0, image=self._background, anchor="nw", tags=("background",))
        self.tag_lower("background")
        offset = CARD_SHADOW + self.padding
        self.coords(self._window, offset, offset)
        self.itemconfigure(self._window, width=width - 2 * offset, height=height - 2 * offset)

    def requested_size(self, inner_width: int, inner_height: int) -> tuple[int, int]:
        """Размер карточки, чтобы внутри поместилось inner_width × inner_height."""
        extra = 2 * (CARD_SHADOW + self.padding)
        return inner_width + extra, inner_height + extra


class Pill(tk.Canvas):
    """Овальная кнопка или метка-«чип». Без command — просто цветная метка статуса."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str = "",
        *,
        command: Callable[[], None] | None = None,
        color: str = theme.ACCENT,
        hover_color: str | None = None,
        text_color: str = "white",
        font: tuple = (theme.FONT_BOLD, 12),
        height: int = 40,
        padx: int = 22,
        parent_bg: str = theme.CARD_BG,
        disabled_color: str = theme.SLATE_SOFT,
        disabled_text: str = theme.TEXT_FAINT,
        outline: str | None = None,
    ) -> None:
        self.disabled_color = disabled_color
        self.disabled_text = disabled_text
        self.outline = outline
        super().__init__(parent, height=height, bg=parent_bg, highlightthickness=0, bd=0)
        self.command = command
        self.text = text
        self.color = color
        self.hover_color = hover_color or color
        self.text_color = text_color
        self.font = tkfont.Font(family=font[0], size=font[1])
        self.pill_height = height
        self.padx = padx
        self.enabled = True
        self.hovered = False
        self._image: ImageTk.PhotoImage | None = None
        if command is not None:
            self.bind("<Enter>", lambda _e: self._set_hover(True))
            self.bind("<Leave>", lambda _e: self._set_hover(False))
            self.bind("<ButtonRelease-1>", self._on_click)
        self._draw()

    def set(
        self,
        text: str | None = None,
        *,
        color: str | None = None,
        text_color: str | None = None,
        hover_color: str | None = None,
        outline: str | None = None,
    ) -> None:
        if text is not None:
            self.text = text
        if color is not None:
            self.color = self.hover_color = color
        if hover_color is not None:
            self.hover_color = hover_color
        if text_color is not None:
            self.text_color = text_color
        if outline is not None:
            self.outline = outline or None
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(cursor="hand2" if enabled and self.command else "")
        self._draw()

    def _set_hover(self, hovered: bool) -> None:
        self.hovered = hovered
        self._draw()

    def _on_click(self, _event: tk.Event) -> None:
        if self.enabled and self.command is not None:
            self.command()

    def _draw(self) -> None:
        width = self.font.measure(self.text) + 2 * self.padx
        if not self.enabled:
            fill, fg = self.disabled_color, self.disabled_text
        else:
            fill = self.hover_color if self.hovered else self.color
            fg = self.text_color
        self.configure(width=width)
        self._image = ImageTk.PhotoImage(
            theme.rounded_box(
                width,
                self.pill_height,
                self.pill_height // 2,
                fill,
                outline=self.outline if self.enabled else None,
                outline_width=1 if self.outline and self.enabled else 0,
            )
        )
        self.delete("all")
        self.create_image(0, 0, image=self._image, anchor="nw")
        self.create_text(width / 2, self.pill_height / 2, text=self.text, font=self.font, fill=fg)
