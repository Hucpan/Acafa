"""Копирование и вставка в полях ввода при любой раскладке клавиатуры.

Tk узнаёт Ctrl+V по букве: при русской или ивритской раскладке клавиша V даёт «м» или «ה»,
и вставка молчит. Здесь сочетания ловятся по коду клавиши, а у полей появляется меню
по правой кнопке мыши (вставить, копировать, вырезать, выделить всё).
"""

from __future__ import annotations

import sys
import tkinter as tk

from .i18n import tr

# код физической клавиши → действие; на Windows это виртуальные коды VK_*, в X11 — свои
if sys.platform == "win32":
    KEYCODES = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>", 65: "select_all"}
else:
    KEYCODES = {55: "<<Paste>>", 54: "<<Copy>>", 53: "<<Cut>>", 38: "select_all"}

LATIN = frozenset("vcxaVCXA")
FIELD_CLASSES = ("Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox")


def _select_all(widget: tk.Misc) -> None:
    if isinstance(widget, tk.Text):
        widget.tag_add("sel", "1.0", "end-1c")
    else:
        widget.select_range(0, "end")  # type: ignore[attr-defined]
        widget.icursor("end")  # type: ignore[attr-defined]


def _action(widget: tk.Misc, action: str) -> str:
    if action == "select_all":
        _select_all(widget)
    else:
        widget.event_generate(action)
    return "break"


def on_control_key(event: tk.Event) -> str | None:
    """Ctrl+клавиша в нелатинской раскладке: латиницу Tk обрабатывает сам."""
    if event.keysym in LATIN:
        return None
    action = KEYCODES.get(event.keycode)
    if action is None:
        return None
    return _action(event.widget, action)


def show_menu(event: tk.Event) -> str:
    widget = event.widget
    widget.focus_set()
    menu = tk.Menu(widget, tearoff=False)
    menu.add_command(label=tr("הדבק"), command=lambda: _action(widget, "<<Paste>>"))
    menu.add_command(label=tr("העתק"), command=lambda: _action(widget, "<<Copy>>"))
    menu.add_command(label=tr("גזור"), command=lambda: _action(widget, "<<Cut>>"))
    menu.add_separator()
    menu.add_command(label=tr("בחר הכל"), command=lambda: _action(widget, "select_all"))
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()
    return "break"


def install(root: tk.Misc) -> None:
    """Подключить для всех полей ввода программы (вызывается один раз при запуске)."""
    for widget_class in (*FIELD_CLASSES, "Text"):
        root.bind_class(widget_class, "<Control-KeyPress>", on_control_key, add="+")
        root.bind_class(widget_class, "<Button-3>", show_menu, add="+")
