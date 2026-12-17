"""Окно дежурного: шапка со статусом, список 70 этажей, план этажа с датчиками,
состояние 4 датчиков выбранного этажа и журнал событий.

Две темы — тёмная и светлая — и три языка (иврит, английский, русский) переключаются кнопками в шапке;
выбор запоминается. В иврите окно справа налево, в английском и русском — зеркально, слева направо.
Этажи в списке сгруппированы по каналам; открыта одна группа, остальные свёрнуты.
"""

from __future__ import annotations

import contextlib
import json
import logging
import queue
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw, ImageTk

from . import app_paths, i18n, theme, updater
from .alarm_popup import AlarmPopup
from .config import AppConfig, BusConfig
from .event_log import EventLog
from .i18n import label, msg, t, tr, ui
from .models import SENSOR_COUNT, BusStatus, NodeFailure, NodeReading, now_local
from .notify import Notifier
from .poller import Message
from .secret_store import SecretStore
from .settings_window import SettingsWindow, check_pin
from .simulator import SimulatedBuilding
from .sound import AlarmSound
from .state import AlarmManager, Building, Event, EventKind, FloorState, FloorStatus, SensorStatus
from .theme import FONT, FONT_BOLD, Palette
from .widgets import Card, Pill

logger = logging.getLogger(__name__)

DRAIN_INTERVAL_MS = 150
BLINK_INTERVAL_MS = 500
RIPPLE_INTERVAL_MS = 50
MAX_MESSAGES_PER_DRAIN = 1000
MAX_LOG_ROWS = 500
TOPMOST_HOLD_MS = 1500
RESIZE_DEBOUNCE_MS = 120
SETTINGS_FILE = "ui_settings.json"
SCROLL_AFTER_REBUILD_MS = 300
LOG_TEXT_MARGIN = 16
UPDATE_CHECK_DELAY_MS = 20_000  # проверка обновлений — когда опрос уже идёт
UPDATES_TAB = 3  # вкладка «כללי» в настройках
UPDATE_COLOR = "#2563eb"
UPDATE_HOVER = "#1d4ed8"
LOG_MESSAGE_WIDTH = 262  # видимая ширина колонки текста в журнале при ASIDE_WIDTH

GAP = 16
LIST_WIDTH = 300
ASIDE_WIDTH = 390
ROW_HEIGHT = 40
ROW_GAP = 6
BUS_ROW_HEIGHT = 46
BUS_ROW_GAP = 8
MARKER_DIAMETER = 30
CAPTION_GAP = 10
RIPPLE_SIZE = 130
RIPPLE_FRAMES = 30
SENSOR_CARD_HEIGHT = 64
SENSOR_CARD_GAP = 10

RED = theme.RED
GREEN = "#22c55e"
AMBER = theme.AMBER
GREY = "#64748b"


@dataclass(frozen=True)
class Look:
    """Как показать состояние: цвет точки, фон и рамка карточки, цвет и текст статуса."""

    dot: str
    bg: str
    border: str
    text_color: str
    text: str


def floor_look(state: FloorState, palette: Palette) -> Look:
    status = state.status
    if status is FloorStatus.LEAK:
        return Look(RED, palette.leak_bg, palette.leak_border, palette.leak_text, t("נזילת מים"))
    if status is FloorStatus.OFFLINE:
        return Look(AMBER, palette.off_bg, palette.off_border, palette.off_text, t("אין תקשורת"))
    if status is FloorStatus.WAITING:
        return Look(GREY, palette.row, palette.row_border, palette.muted, t("ממתין"))
    if status is FloorStatus.NOT_INSTALLED:
        return Look(palette.faint, palette.row, palette.row_border, palette.faint, "")
    return Look(GREEN, palette.row, palette.row_border, palette.ok_text, "")


def sensor_look(state: FloorState, number: int, palette: Palette) -> Look:
    """Статус одного датчика для карточки слева и маркера на плане."""
    if not state.installed:
        return Look(GREY, palette.na_bg, palette.na_border, palette.muted, t("אין בקר בקומה"))
    status = state.sensors[number - 1]
    if status is SensorStatus.WET:
        return Look(RED, palette.leak_bg, palette.leak_border, palette.leak_text, t("נזילה פעילה!"))
    if status is SensorStatus.NOT_CONNECTED:
        return Look(GREY, palette.na_bg, palette.na_border, palette.muted, t("לא מחובר"))
    if state.online is False:
        return Look(AMBER, palette.off_bg, palette.off_border, palette.off_text, t("אין תקשורת"))
    if status is SensorStatus.UNKNOWN:
        return Look(GREY, palette.na_bg, palette.na_border, palette.muted, t("ממתין לנתונים"))
    return Look(GREEN, palette.ok_bg, palette.ok_border, palette.ok_text, t("תקין"))


def ripple_frames() -> list[Image.Image]:
    """Кадры «волны» вокруг мокрого датчика: два кольца расходятся и гаснут."""
    scale = 2
    size = RIPPLE_SIZE * scale
    center = size / 2
    start = MARKER_DIAMETER / 2 * scale
    red, green, blue = 239, 68, 68
    frames = []
    for frame in range(RIPPLE_FRAMES):
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        for wave in range(2):
            phase = (frame / RIPPLE_FRAMES + wave / 2) % 1.0
            radius = start + (center - 4 - start) * phase
            alpha = round(170 * (1 - phase) ** 1.5)
            draw.ellipse(
                (center - radius, center - radius, center + radius, center + radius),
                fill=(red, green, blue, alpha // 3),
                outline=(red, green, blue, alpha),
                width=3 * scale,
            )
        frames.append(image.resize((RIPPLE_SIZE, RIPPLE_SIZE), Image.Resampling.LANCZOS))
    return frames


class LeakMonitorApp:
    def __init__(
        self,
        root: tk.Tk,
        config: AppConfig,
        building: Building,
        messages: queue.Queue[Message],
        event_log: EventLog,
        sound: AlarmSound,
        simulation: SimulatedBuilding | None,
        on_exit: Callable[[], None],
        *,
        config_path: Path | None = None,
        notifier: Notifier | None = None,
        secrets: SecretStore | None = None,
        on_restart: Callable[[], None] | None = None,
        on_install_update: Callable[[Path], None] | None = None,
    ) -> None:
        self.root = root
        self.config = config
        self.building = building
        self.messages = messages
        self.event_log = event_log
        self.sound = sound
        self.simulation = simulation
        self.on_exit = on_exit
        self.config_path = config_path
        self.notifier = notifier
        self.active_alarm_count = 0  # для строки «активных тревог» в уведомлениях
        if notifier is not None:
            notifier.active_alarms = lambda: self.active_alarm_count
        self.secrets = secrets
        self.on_restart = on_restart
        self.on_install_update = on_install_update
        self.new_release: updater.Release | None = None  # найдена при запуске — кнопка в шапке
        self.settings_window: SettingsWindow | None = None
        self.alarms = AlarmManager()
        self.bus_ports: dict[int, BusStatus] = {}
        self.blink_on = False
        self.log_events: list[Event] = []  # новые в начале; нужны, чтобы перестроить журнал при смене темы
        self.settings_path = config.log_directory.parent / SETTINGS_FILE
        self.palette = theme.PALETTES.get(self._load_settings().get("theme", "dark"), theme.DARK)
        i18n.load_language(self.settings_path)

        self.popup = AlarmPopup(
            root,
            self.acknowledge,
            lambda number: label(config.plan.label(number)),
            on_open_map=self.open_floor_on_map,
        )
        self.popup.set_theme(self.palette.name)
        self.images = theme.ImageCache()
        self.caption_font = tkfont.Font(family=FONT_BOLD, size=11)
        self.notice_font = tkfont.Font(family=FONT_BOLD, size=12)
        self.log_font = tkfont.Font(family=FONT, size=10)
        self._ripples = [ImageTk.PhotoImage(frame) for frame in ripple_frames()]
        self._ripple_frame = 0
        self._occupied: list[tuple[float, float, float, float]] = []

        installed = [floor for bus in config.buses for floor in bus.installed]
        self.selected_floor = installed[0] if installed else config.buses[0].zone[0]
        start_bus = config.bus_of_floor(self.selected_floor)
        self.open_bus: int | None = start_bus.id if start_bus else None  # открытая группа этажей

        self.plan_gray = self._load_plan_image()
        self.plan_photo: ImageTk.PhotoImage | None = None
        self.plan_geometry = (0.0, 0.0, 1.0)  # смещение x, y и масштаб картинки на холсте
        self._resize_job: str | None = None
        self.container: tk.Frame | None = None

        self.root.geometry("1500x920")
        self.root.minsize(1200, 760)
        with contextlib.suppress(tk.TclError):
            self.root.state("zoomed")  # в диспетчерской окно на весь экран
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._confirm_exit)
        self.root.after(DRAIN_INTERVAL_MS, self._drain_messages)
        self.root.after(BLINK_INTERVAL_MS, self._blink)
        self.root.after(RIPPLE_INTERVAL_MS, self._animate_ripples)
        self.root.after(UPDATE_CHECK_DELAY_MS, self._check_updates_on_start)
        self._redraw_all()

    # ---------- настройки и тема ----------

    def _load_settings(self) -> dict:
        try:
            return json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_settings(self) -> None:
        settings = self._load_settings()
        settings["theme"] = self.palette.name
        settings["language"] = i18n.language()
        try:
            self.settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            logger.exception("Не удалось сохранить настройки окна в %s", self.settings_path)

    def toggle_theme(self) -> None:
        self.palette = theme.LIGHT if self.palette is theme.DARK else theme.DARK
        self._save_settings()
        self.images = theme.ImageCache()
        self.popup.set_theme(self.palette.name)
        self._rebuild()

    def set_language(self, code: str) -> None:
        if code == i18n.language():
            return
        i18n.set_language(code)
        self._save_settings()
        self._rebuild()

    def _language_menu(self) -> None:
        menu = tk.Menu(self.root, tearoff=False, font=(FONT, 11))
        for code, name in i18n.LANGUAGES.items():
            mark = "✓  " if code == i18n.language() else "    "
            menu.add_command(label=mark + name, command=lambda code=code: self.set_language(code))
        button = self.language_button
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height() + 4)

    def _rebuild(self) -> None:
        """Перестроить окно (смена темы или языка); открытое окно тревоги перерисовывается."""
        self._build_ui()
        self._redraw_all()
        self.root.after(SCROLL_AFTER_REBUILD_MS, lambda: self._scroll_to_floor(self.selected_floor))
        if self.popup.is_open and self.alarms.pending:
            self._show_popup()

    # ---------- построение окна ----------

    def _build_ui(self) -> None:
        if self.container is not None:
            self.container.destroy()
        palette = self.palette
        self.root.title(t("AltExFlood — מערכת ניטור ובקרת נזילות מים") + (t(" (סימולציה)") if self.simulation else ""))
        rtl = i18n.is_rtl()
        # список этажей — со стороны начала чтения: справа в иврите, слева в английском и русском
        self.list_column, self.aside_column = (2, 0) if rtl else (0, 2)
        self.root.configure(bg=palette.app_bg)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        self.container = container = tk.Frame(self.root, bg=palette.app_bg)
        container.grid(row=0, column=0, sticky="nsew")
        # колонки слева направо: датчики и журнал | план | список этажей (справа, как читают на иврите)
        container.columnconfigure(1, weight=1)
        container.rowconfigure(1, weight=1)
        self._style_ttk()
        self._build_header()
        self._build_aside()
        self._build_plan()
        self._build_floor_list()

        hint = tr("לחיצה על קומה — התוכנית שלה  ·  לחיצה כפולה על אירוע ביומן — מעבר לקומה")
        if self.simulation is not None:
            hint = tr("סימולציה: לחיצה על חיישן — מים/יבש  ·  לחיצה ימנית על קומה — ניתוק בקר")
        tk.Label(
            container, text=hint, anchor=i18n.anchor_start(), font=(FONT, 9), fg=palette.faint, bg=palette.app_bg
        ).grid(row=2, column=0, columnspan=3, sticky="ew", padx=GAP + 10, pady=(0, 6))

        self._refill_log()

    def _style_ttk(self) -> None:
        palette = self.palette
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "Log.Treeview",
            background=palette.panel,
            fieldbackground=palette.panel,
            foreground=palette.text,
            rowheight=30,
            font=(FONT, 10),
            borderwidth=0,
            relief="flat",
        )
        style.layout("Log.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.map("Log.Treeview", background=[("selected", palette.row)], foreground=[("selected", palette.text)])
        # тонкая полоса прокрутки без стрелок
        for name in ("Log.Vertical.TScrollbar", "Floors.Vertical.TScrollbar"):
            style.layout(
                name,
                [
                    (
                        "Vertical.Scrollbar.trough",
                        {"children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})], "sticky": "ns"},
                    )
                ],
            )
            style.configure(
                name,
                arrowsize=6,
                gripcount=0,
                background=palette.scrollbar,
                darkcolor=palette.scrollbar,
                lightcolor=palette.scrollbar,
                troughcolor=palette.panel,
                bordercolor=palette.panel,
                relief="flat",
            )

    def _card(self, column: int, *, row: int = 1, **grid: object) -> tuple[Card, tk.Frame]:
        card = Card(self.container, palette=self.palette, padding=6)
        card.grid(row=row, column=column, sticky="nsew", **grid)
        return card, card.body

    def _card_title(self, body: tk.Frame, text: str = "") -> tk.Label:
        palette = self.palette
        label = tk.Label(
            body,
            text=ui(text),
            font=(FONT_BOLD, 13),
            fg=palette.text,
            bg=palette.panel,
            anchor=i18n.anchor_start(),
            padx=18,
            pady=12,
        )
        label.pack(fill="x")
        tk.Frame(body, height=1, bg=palette.panel_border).pack(fill="x")
        return label

    def _build_header(self) -> None:
        palette = self.palette
        header = tk.Frame(self.container, bg=palette.header_bg)
        header.grid(row=0, column=0, columnspan=3, sticky="ew")
        tk.Frame(header, height=1, bg=palette.panel_border).pack(side="bottom", fill="x")
        bar = tk.Frame(header, bg=palette.header_bg)
        bar.pack(fill="x", padx=GAP + 6, pady=12)
        pill = {"parent_bg": palette.header_bg, "height": 34, "padx": 16, "font": (FONT, 11)}

        self.logo_image = ImageTk.PhotoImage(theme.droplet_logo(34, "#f59e0b"))
        start, end = i18n.side_start(), i18n.side_end()
        tk.Label(bar, image=self.logo_image, bg=palette.header_bg).pack(side=start)
        tk.Label(
            bar, text=tr("מערכת ניטור ובקרת נזילות מים"), font=(FONT_BOLD, 17), fg=palette.text, bg=palette.header_bg
        ).pack(side=start, padx=i18n.pad(10, 0))
        tk.Frame(bar, width=1, height=30, bg=palette.panel_border).pack(side=start, padx=16)

        self.system_chip = Pill(bar, **pill)
        self.system_chip.pack(side=start, padx=4)
        self.sensors_chip = Pill(bar, **pill)
        self.sensors_chip.pack(side=start, padx=4)
        self.alarms_chip = Pill(bar, **pill)
        self.alarms_chip.pack(side=start, padx=4)
        button = {
            "color": palette.button_bg,
            "hover_color": palette.button_hover,
            "text_color": palette.text,
            "outline": palette.panel_border,
            **pill,
        }

        self.theme_button = Pill(
            bar, tr("מצב בהיר" if palette is theme.DARK else "מצב כהה"), command=self.toggle_theme, **button
        )
        self.theme_button.pack(side=end, padx=4)
        self.language_button = Pill(bar, "🌐 " + i18n.LANGUAGES[i18n.language()], command=self._language_menu, **button)
        self.language_button.pack(side=end, padx=4)
        if self.config_path is not None and self.secrets is not None:
            Pill(bar, tr("⚙ הגדרות"), command=self.open_settings, **button).pack(side=end, padx=4)
        if self.new_release is not None:
            Pill(
                bar,
                tr("⬆ גרסה {version} זמינה", version=self.new_release.version),
                command=lambda: self.open_settings(UPDATES_TAB),
                color=UPDATE_COLOR,
                hover_color=UPDATE_HOVER,
                text_color="#ffffff",
                outline=UPDATE_COLOR,
                **pill,
            ).pack(side=end, padx=4)
        if self.simulation is not None:
            Pill(
                bar, tr("סימולציה"), color=palette.off_bg, text_color=palette.off_text, outline="#b4882c", **pill
            ).pack(side=end, padx=4)
        self.ack_button = Pill(
            bar,
            tr("התקבל — השתק אזעקה"),
            command=self.acknowledge,
            color=theme.RED,
            hover_color=theme.RED_DARK,
            disabled_color=palette.chip,
            disabled_text=palette.faint,
            parent_bg=palette.header_bg,
            height=34,
            padx=18,
            font=(FONT_BOLD, 11),
        )
        self.ack_button.pack(side=end, padx=4)
        self.ack_button.set_enabled(self.alarms.sound_required)
        self.clock = tk.Label(bar, text="", font=(FONT, 12), fg=palette.muted, bg=palette.header_bg)
        self.clock.pack(side=end, padx=14)

    def _build_floor_list(self) -> None:
        card, body = self._card(self.list_column, padx=i18n.pad(GAP, 0), pady=GAP)
        card.configure(width=LIST_WIDTH)
        floors = sum(len(bus.zone) for bus in self.config.buses)
        self._card_title(body, t("רשימת קומות ({floors} קומות)", floors=floors))
        frame = tk.Frame(body, bg=self.palette.panel)
        frame.pack(fill="both", expand=True, padx=i18n.pad(0, 4), pady=8)
        self.floor_list = tk.Canvas(frame, bg=self.palette.panel, highlightthickness=0)
        scroll = ttk.Scrollbar(
            frame, orient="vertical", command=self.floor_list.yview, style="Floors.Vertical.TScrollbar"
        )
        self.floor_list.configure(yscrollcommand=scroll.set)
        scroll.pack(side=i18n.side_end(), fill="y")
        self.floor_list.pack(side=i18n.side_end(), fill="both", expand=True)
        self.floor_list.bind("<Configure>", lambda _e: self._redraw_floor_list())
        self.floor_list.bind("<Enter>", lambda _e: self.root.bind_all("<MouseWheel>", self._on_wheel))
        self.floor_list.bind("<Leave>", lambda _e: self.root.unbind_all("<MouseWheel>"))

    def _build_plan(self) -> None:
        palette = self.palette
        _, body = self._card(1, padx=GAP, pady=GAP)
        head = tk.Frame(body, bg=palette.panel)
        head.pack(fill="x")
        self.plan_title = tk.Label(head, text="", font=(FONT_BOLD, 15), fg=palette.text, bg=palette.panel)
        self.plan_title.pack(side=i18n.side_start(), padx=i18n.pad(18, 0), pady=10)
        self.plan_chip = Pill(head, font=(FONT_BOLD, 10), height=26, padx=14, parent_bg=palette.panel)
        self.plan_chip.pack(side=i18n.side_start(), padx=4)
        self.plan_info = tk.Label(head, text="", font=(FONT, 10), fg=palette.muted, bg=palette.panel)
        self.plan_info.pack(side=i18n.side_end(), padx=18)
        tk.Frame(body, height=1, bg=palette.panel_border).pack(fill="x")
        self.plan = tk.Canvas(body, bg=palette.plan_bg, highlightthickness=0)
        self.plan.pack(fill="both", expand=True, padx=1, pady=(0, 14))
        self.plan.bind("<Configure>", self._on_plan_resize)

    def _build_aside(self) -> None:
        palette = self.palette
        aside = tk.Frame(self.container, bg=palette.app_bg, width=ASIDE_WIDTH)
        aside.grid(row=1, column=self.aside_column, sticky="nsew", padx=i18n.pad(0, GAP), pady=GAP)
        aside.grid_propagate(False)
        aside.columnconfigure(0, weight=1)
        aside.rowconfigure(1, weight=1)

        sensors_height = 46 + 12 + SENSOR_COUNT * (SENSOR_CARD_HEIGHT + SENSOR_CARD_GAP) + 34 + 2 * 12
        card = Card(aside, palette=palette, padding=6, height=sensors_height)
        card.grid(row=0, column=0, sticky="ew")
        self.sensors_title = self._card_title(card.body)
        self.sensor_panel = tk.Canvas(card.body, bg=palette.panel, highlightthickness=0)
        self.sensor_panel.pack(fill="both", expand=True, padx=12, pady=10)
        self.sensor_panel.bind("<Configure>", lambda _e: self._redraw_sensor_panel())

        card = Card(aside, palette=palette, padding=6)
        card.grid(row=1, column=0, sticky="nsew", pady=(GAP, 0))
        self._card_title(card.body, t("יומן אירועים אחרונים"))
        frame = tk.Frame(card.body, bg=palette.panel)
        frame.pack(fill="both", expand=True, padx=i18n.pad(10, 6), pady=8)
        self.log = ttk.Treeview(frame, columns=("message", "time"), show="tree", style="Log.Treeview")
        # время — со стороны начала строки
        self.log.configure(displaycolumns=("message", "time") if i18n.is_rtl() else ("time", "message"))
        self.log.column("#0", width=0, stretch=False)
        self.log.column("message", width=ASIDE_WIDTH - 110, anchor=i18n.anchor_start(), stretch=True)
        self.log.column("time", width=70, anchor=i18n.anchor_start(), stretch=False)
        self.log.tag_configure("alarm", background=palette.log_alarm_bg, foreground=palette.leak_text)
        self.log.tag_configure("good", background=palette.log_good_bg, foreground=palette.ok_text)
        self.log.tag_configure("info", background=palette.panel, foreground=palette.text)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.log.yview, style="Log.Vertical.TScrollbar")
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side=i18n.side_end(), fill="y")
        self.log.pack(side=i18n.side_end(), fill="both", expand=True)
        self.log.bind("<Double-1>", self._on_log_double_click)
        # ширина журнала стала известна или поменялась — строки укорачиваются заново
        self._log_width = 0
        self.log.bind("<Configure>", self._on_log_resize)
        self._log_floors: dict[str, int] = {}

    def _load_plan_image(self) -> Image.Image | None:
        try:
            return Image.open(self.config.plan.image).convert("L")
        except OSError:
            logger.exception("Не удалось открыть план этажа %s", self.config.plan.image)
            return None

    # ---------- обработка сообщений от шин ----------

    def _drain_messages(self) -> None:
        events: list[Event] = []
        processed = 0
        try:
            while processed < MAX_MESSAGES_PER_DRAIN:
                message = self.messages.get_nowait()
                processed += 1
                events.extend(self._apply_message(message))
        except queue.Empty:
            pass

        for event in events:
            self.event_log.write(event)
            self._add_log_row(event)
        if self.notifier is not None:
            self.notifier.submit(events)
        new_alarms = self.alarms.register(events)
        if new_alarms:
            self._on_new_alarms(new_alarms)
        if processed:
            self._redraw_all()
        self.clock.configure(text=now_local().strftime("%d/%m/%Y  |  %H:%M:%S"))
        self.root.after(DRAIN_INTERVAL_MS, self._drain_messages)

    def _apply_message(self, message: Message) -> list[Event]:
        if isinstance(message, NodeReading):
            return self.building.apply_reading(message)
        if isinstance(message, NodeFailure):
            return self.building.apply_failure(message)
        self.bus_ports[message.bus_id] = message
        bus = self._bus(message.bus_id)
        name = msg(bus.name) if bus else message.bus_id
        return [
            Event(message.timestamp, EventKind.BUS, None, None, msg("{bus}: {text}", bus=name, text=message.message))
        ]

    def _on_new_alarms(self, new_alarms: list[Event]) -> None:
        leaks = [event for event in new_alarms if event.kind is EventKind.LEAK]
        current_is_leak = self.building.floors[self.selected_floor].status is FloorStatus.LEAK
        # на этаж с водой переходим всегда; на «нет связи» — только если сейчас не смотрим на воду
        target = leaks[0] if leaks else (None if current_is_leak else new_alarms[0])
        if target is not None and target.floor is not None:
            self.selected_floor = target.floor
            self._scroll_to_floor(target.floor)
        self.sound.set_active(True)
        self.ack_button.set_enabled(True)
        self._show_popup()
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(TOPMOST_HOLD_MS, lambda: self.root.attributes("-topmost", False))

    def acknowledge(self) -> None:
        accepted = self.alarms.acknowledge()
        self.sound.set_active(False)
        self.ack_button.set_enabled(False)
        self.popup.close()
        if accepted:
            event = Event(
                now_local(), EventKind.ACK, None, None, msg("התורן אישר אזעקות: {count}", count=len(accepted))
            )
            self.event_log.write(event)
            self._add_log_row(event)
            if self.notifier is not None:
                self.notifier.submit([event])
        self._redraw_all()

    # ---------- всплывающее окно ----------

    def open_floor_on_map(self, floor: int) -> None:
        """Кнопка «פתיחה במפה»: окно тревоги прячется, на плане открывается этаж. Тревога не принимается."""
        self.select_floor(floor)
        self._scroll_to_floor(floor)
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _show_popup(self) -> None:
        self.popup.show(self.alarms.pending, center_over=self.plan)

    # ---------- отрисовка ----------

    def _blink(self) -> None:
        self.blink_on = not self.blink_on
        if self.alarms.sound_required:
            self._redraw_floor_list()
            self._redraw_markers()
            self.popup.pulse(self.blink_on)
            self._redraw_header()
        self.root.after(BLINK_INTERVAL_MS, self._blink)

    def _animate_ripples(self) -> None:
        self._ripple_frame = (self._ripple_frame + 1) % RIPPLE_FRAMES
        with contextlib.suppress(tk.TclError):
            self.plan.itemconfigure("ripple", image=self._ripples[self._ripple_frame])
        self.root.after(RIPPLE_INTERVAL_MS, self._animate_ripples)

    def _redraw_all(self) -> None:
        self._redraw_header()
        self._redraw_floor_list()
        self._redraw_plan_header()
        self._redraw_markers()
        self._redraw_sensor_panel()

    def _redraw_header(self) -> None:
        palette = self.palette
        states = list(self.building.floors.values())
        installed = [state for state in states if state.installed]
        leak_sensors = sum(len(state.wet_sensors) for state in states)
        offline = [state for state in states if state.status is FloorStatus.OFFLINE]
        waiting = [state for state in states if state.status is FloorStatus.WAITING]
        port_errors = [status for status in self.bus_ports.values() if not status.port_ok]

        if leak_sensors:
            text, color = t("נזילה"), palette.leak_text
        elif offline or port_errors:
            text, color = t("תקלת תקשורת"), palette.off_text
        elif waiting:
            text, color = t("ממתין לבקרים"), palette.muted
        else:
            text, color = t("תקין"), palette.ok_text
        self.system_chip.set(tr("מצב מערכת: {text}", text=text), color=palette.chip, text_color=color)

        connected = [
            status for state in installed for status in state.sensors if status is not SensorStatus.NOT_CONNECTED
        ]
        active = sum(
            1
            for state in installed
            if state.online
            for status in state.sensors
            if status in (SensorStatus.DRY, SensorStatus.WET)
        )
        self.sensors_chip.set(
            tr("חיישנים פעילים: {active} / {total}", active=active, total=len(connected)),
            color=palette.chip,
            text_color=palette.text,
        )

        alarms = leak_sensors + len(offline)
        self.active_alarm_count = alarms
        if alarms:
            bright = self.blink_on or not self.alarms.sound_required
            self.alarms_chip.set(
                tr("● התראות פעילות: {count}", count=alarms),
                color=palette.leak_bg,
                text_color=palette.leak_text if bright else palette.leak_border,
            )
        else:
            self.alarms_chip.set(tr("התראות פעילות: 0"), color=palette.chip, text_color=palette.muted)

    # ----- список этажей -----

    def _list_rows(self) -> list[tuple[str, object]]:
        """Строки списка сверху вниз: заголовок канала, а этажи — только у открытой группы, от верхнего к нижнему."""
        rows: list[tuple[str, object]] = []
        for bus in sorted(self.config.buses, key=lambda item: max(item.zone), reverse=True):
            rows.append(("bus", bus))
            if bus.id == self.open_bus:
                rows.extend(("floor", floor) for floor in sorted(bus.zone, reverse=True))
        return rows

    @staticmethod
    def _row_height(kind: str) -> int:
        return BUS_ROW_HEIGHT + BUS_ROW_GAP if kind == "bus" else ROW_HEIGHT + ROW_GAP

    def _redraw_floor_list(self) -> None:
        canvas = self.floor_list
        width = canvas.winfo_width() - 10
        if width < 50:
            return
        canvas.delete("all")
        y = 2
        for kind, item in self._list_rows():
            if kind == "bus":
                self._draw_bus_row(item, width, y)  # type: ignore[arg-type]
            else:
                self._draw_floor_row(self.building.floors[item], width, y)  # type: ignore[index]
            y += self._row_height(kind)
        canvas.configure(scrollregion=(0, 0, width, y))
        i18n.mirror_canvas(canvas, width)

    def _draw_bus_row(self, bus: BusConfig, width: int, y: int) -> None:
        """Заголовок группы: стрелка, название канала и его этажи; слева — тревоги в группе или состояние порта."""
        palette = self.palette
        canvas = self.floor_list
        is_open = bus.id == self.open_bus
        states = [self.building.floors[floor] for floor in bus.zone]
        leaks = sum(state.status is FloorStatus.LEAK for state in states)
        offline = sum(state.status is FloorStatus.OFFLINE for state in states)
        pending = any(self.alarms.is_pending(floor) for floor in bus.zone)
        if leaks:
            bg, border = palette.leak_bg, palette.leak_border
        elif offline:
            bg, border = palette.off_bg, palette.off_border
        else:
            bg, border = palette.chip, palette.select if is_open else palette.row_border
        tag = f"bus{bus.id}"
        middle = y + BUS_ROW_HEIGHT / 2
        box = self.images.box(width, BUS_ROW_HEIGHT, 14, bg, outline=border, outline_width=2 if is_open else 1)
        canvas.create_image(width / 2, middle, image=box, tags=(tag,))
        chevron = "▾" if is_open else "◂" if i18n.is_rtl() else "▸"
        canvas.create_text(width - 18, middle, text=chevron, font=(FONT_BOLD, 13), fill=palette.muted, tags=(tag,))
        canvas.create_text(
            width - 34,
            middle - 8,
            text=ui(label(bus.name)),
            anchor="e",
            font=(FONT_BOLD, 11),
            fill=palette.text,
            tags=(tag,),
        )
        canvas.create_text(
            width - 34,
            middle + 10,
            text=tr("קומות {first}–{last}", first=min(bus.zone), last=max(bus.zone)),
            anchor="e",
            font=(FONT, 9),
            fill=palette.muted,
            tags=(tag,),
        )

        port = self.bus_ports.get(bus.id)
        if leaks:
            text, color = t("נזילה: {count}", count=leaks), RED
        elif offline:
            text, color = t("אין תקשורת: {count}", count=offline), AMBER
        elif not bus.installed:
            text, color = t("לא בשימוש"), palette.faint
        elif port is None:
            text, color = t("{port} · מתחבר…", port=bus.port), palette.muted
        elif port.port_ok:
            text, color = t("{port} · מחובר", port=bus.port), GREEN
        else:
            text, color = t("{port} · תקלה", port=bus.port), RED
        dot = bg if pending and self.blink_on else color
        canvas.create_image(18, middle, image=self.images.box(10, 10, 5, dot), tags=(tag,))
        weight = FONT_BOLD if leaks or offline else FONT
        text_color = color if leaks or offline else palette.muted
        canvas.create_text(30, middle, text=ui(text), anchor="w", font=(weight, 9), fill=text_color, tags=(tag,))
        canvas.tag_bind(tag, "<Button-1>", lambda _event, bus_id=bus.id: self.toggle_bus(bus_id))
        canvas.tag_bind(tag, "<Enter>", lambda _event: canvas.configure(cursor="hand2"))
        canvas.tag_bind(tag, "<Leave>", lambda _event: canvas.configure(cursor=""))

    def toggle_bus(self, bus_id: int) -> None:
        """Открыть группу этажей канала (остальные сворачиваются) или свернуть открытую."""
        self.open_bus = None if self.open_bus == bus_id else bus_id
        self._redraw_floor_list()
        self._scroll_to_row(lambda kind, item: kind == "bus" and item.id == bus_id, center=False)  # type: ignore[union-attr]

    def _draw_floor_row(self, state: FloorState, width: int, y: int) -> None:
        palette = self.palette
        look = floor_look(state, palette)
        selected = state.floor == self.selected_floor
        pending = self.alarms.is_pending(state.floor)
        border = palette.select if selected else look.border
        image = self.images.box(width, ROW_HEIGHT, 10, look.bg, outline=border, outline_width=2 if selected else 1)
        tag = f"floor{state.floor}"
        canvas = self.floor_list
        middle = y + ROW_HEIGHT / 2
        canvas.create_image(width / 2, middle, image=image, tags=(tag,))
        dot = look.dot if not (pending and self.blink_on) else palette.row
        canvas.create_image(width - 16, middle, image=self.images.box(10, 10, 5, dot), tags=(tag,))
        weight = FONT_BOLD if selected or state.status is FloorStatus.LEAK else FONT
        text_color = palette.faint if state.status is FloorStatus.NOT_INSTALLED else palette.text
        canvas.create_text(
            width - 30,
            middle,
            text=tr("קומה {floor}", floor=state.floor),
            anchor="e",
            font=(weight, 11),
            fill=text_color,
            tags=(tag,),
        )
        if look.text:
            canvas.create_text(
                14, middle, text=ui(look.text), anchor="w", font=(FONT_BOLD, 10), fill=look.text_color, tags=(tag,)
            )
        canvas.tag_bind(tag, "<Button-1>", lambda _event, floor=state.floor: self.select_floor(floor))
        if self.simulation is not None:
            canvas.tag_bind(tag, "<Button-3>", lambda _event, floor=state.floor: self._sim_toggle_online(floor))

    def _scroll_to_floor(self, floor: int) -> None:
        """Показать этаж в списке: открыть его группу и прокрутить к нему."""
        bus = self.config.bus_of_floor(floor)
        if bus is not None and bus.id != self.open_bus:
            self.open_bus = bus.id
            self._redraw_floor_list()
        self._scroll_to_row(lambda kind, item: kind == "floor" and item == floor, center=True)

    def _scroll_to_row(self, match: Callable[[str, object], bool], *, center: bool) -> None:
        y = 2
        for kind, item in self._list_rows():
            if match(kind, item):
                break
            y += self._row_height(kind)
        region = self.floor_list.cget("scrollregion").split()
        total = float(region[3]) if len(region) == 4 else 0
        visible = self.floor_list.winfo_height()
        if total > visible:
            top = y - visible / 2 if center else y - 2
            self.floor_list.yview_moveto(max(0.0, top / total))
        else:
            self.floor_list.yview_moveto(0.0)

    def _on_wheel(self, event: tk.Event) -> None:
        self.floor_list.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def select_floor(self, floor: int) -> None:
        self.selected_floor = floor
        self._redraw_floor_list()
        self._redraw_plan_header()
        self._redraw_markers()
        self._redraw_sensor_panel()

    # ----- план этажа -----

    def _redraw_plan_header(self) -> None:
        palette = self.palette
        state = self.building.floors[self.selected_floor]
        bus = self._bus(state.bus_id)
        self.plan_title.configure(text=tr("תוכנית קומה {floor}", floor=state.floor))
        look = floor_look(state, palette)
        chip_text = {
            FloorStatus.OK: t("תקין"),
            FloorStatus.NOT_INSTALLED: t("אין בקר בקומה"),
        }.get(state.status, look.text)
        chip_color = palette.ok_bg if state.status is FloorStatus.OK else look.bg
        chip_text_color = palette.ok_text if state.status is FloorStatus.OK else look.text_color
        self.plan_chip.set(ui(chip_text), color=chip_color, text_color=chip_text_color)
        details = [f"{label(bus.name)} ({bus.port})" if bus else t("ערוץ {bus}", bus=state.bus_id)]
        if state.last_seen is not None:
            details.append(t("תשובה אחרונה {time}", time=f"{state.last_seen:%H:%M:%S}"))
        if state.last_error:
            details.append(t("שגיאה: {error} ×{count}", error=state.last_error, count=state.consecutive_failures))
        self.plan_info.configure(text=ui("  ·  ".join(details)))

    def _on_plan_resize(self, _event: tk.Event) -> None:
        if self._resize_job is not None:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(RESIZE_DEBOUNCE_MS, self._render_plan_image)

    def _render_plan_image(self) -> None:
        self._resize_job = None
        canvas = self.plan
        canvas.delete("image")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        margin = 24
        if self.plan_gray is None or width < 10 or height < 10:
            canvas.create_text(
                width / 2, height / 2, text=tr("תוכנית הקומה לא נמצאה"), fill=self.palette.muted, tags=("image",)
            )
            self._redraw_markers()
            return
        source_w, source_h = self.plan_gray.size
        scale = min((width - 2 * margin) / source_w, (height - 2 * margin) / source_h)
        size = (max(int(source_w * scale), 1), max(int(source_h * scale), 1))
        offset_x, offset_y = (width - size[0]) / 2, (height - size[1]) / 2
        resized = self.plan_gray.resize(size, Image.Resampling.LANCZOS)
        tinted = theme.tinted_lines(resized, self.palette.plan_lines, self.palette.plan_bg)
        self.plan_photo = ImageTk.PhotoImage(tinted)
        canvas.create_image(offset_x, offset_y, image=self.plan_photo, anchor="nw", tags=("image",))
        canvas.tag_lower("image")
        self.plan_geometry = (offset_x, offset_y, scale)
        self._redraw_markers()

    def _redraw_markers(self) -> None:
        canvas = self.plan
        canvas.delete("marker")
        state = self.building.floors[self.selected_floor]
        if self.plan_gray is None:
            return
        offset_x, offset_y, scale = self.plan_geometry
        source_w, source_h = self.plan_gray.size

        placed: list[tuple[int, str, float, float]] = []
        for placement in self.config.plan.sensors:
            if not 1 <= placement.number <= SENSOR_COUNT:
                continue
            x = offset_x + placement.x * source_w * scale
            y = offset_y + placement.y * source_h * scale
            self._draw_marker(state, placement.number, x, y)
            placed.append((placement.number, label(placement.label), x, y))

        # подписи — вторым проходом, чтобы обходить все кружки и друг друга
        radius = MARKER_DIAMETER / 2
        self._occupied = [(x - radius, y - radius, x + radius, y + radius) for _, _, x, y in placed]
        for number, caption, x, y in placed:
            self._draw_caption(state, number, caption, x, y)

        if state.status is FloorStatus.NOT_INSTALLED:
            self._plan_notice(t("בקומה זו אין בקר"), self.palette.na_bg, self.palette.muted)
        elif state.online is False:
            self._plan_notice(
                t("אין תקשורת עם הבקר — מוצגים הנתונים האחרונים"), self.palette.off_bg, self.palette.off_text
            )

    def _canvas_pill(
        self, x: float, y: float, text: str, fill: str, fg: str, border: str, font: tkfont.Font, tags: tuple
    ) -> None:
        """Подпись-«таблетка» на плане со скруглёнными углами и тонкой рамкой."""
        width, height = self._pill_size(text, font)
        image = self.images.box(width, height, 9, fill, outline=border, outline_width=1)
        self.plan.create_image(x, y, image=image, tags=tags)
        self.plan.create_text(x, y, text=ui(text), font=font, fill=fg, tags=tags)

    @staticmethod
    def _pill_size(text: str, font: tkfont.Font) -> tuple[int, int]:
        return font.measure(text) + 24, font.metrics("linespace") + 10

    def _plan_notice(self, text: str, fill: str, fg: str) -> None:
        self._canvas_pill(self.plan.winfo_width() / 2, 26, text, fill, fg, fg, self.notice_font, ("marker",))

    def _draw_marker(self, state: FloorState, number: int, x: float, y: float) -> None:
        """Кружок датчика; у мокрого — расходящиеся волны и мигание, пока тревога не принята."""
        palette = self.palette
        look = sensor_look(state, number, palette)
        wet = state.installed and state.sensors[number - 1] is SensorStatus.WET
        tag = f"sensor{number}"
        tags = ("marker", tag)
        if wet:
            self.plan.create_image(x, y, image=self._ripples[self._ripple_frame], tags=("marker", "ripple", tag))
        fill = look.dot
        if wet and self.blink_on and self.alarms.is_pending(state.floor, number):
            fill = "#fca5a5"
        rim = "#fecaca" if wet else palette.marker_rim
        glow = theme.RED if wet else theme.SHADOW_COLOR
        image = self.images.box(
            MARKER_DIAMETER,
            MARKER_DIAMETER,
            MARKER_DIAMETER // 2,
            fill,
            outline=rim,
            outline_width=3,
            shadow=10,
            shadow_color=glow,
            shadow_alpha=170 if wet else 50,
            shadow_offset=0 if wet else 2,
        )
        self.plan.create_image(x, y, image=image, tags=tags)
        self.plan.create_text(x, y, text=str(number), font=(FONT_BOLD, 10), fill="white", tags=tags)
        if self.simulation is not None:
            self.plan.tag_bind(tag, "<Button-1>", lambda _event, n=number: self._sim_toggle_wet(n))

    def _draw_caption(self, state: FloorState, number: int, name: str, x: float, y: float) -> None:
        """Название датчика над кружком; если там занято — под ним, справа или слева."""
        palette = self.palette
        caption = name or t("חיישן {number}", number=number)
        width, height = self._pill_size(caption, self.caption_font)
        radius = MARKER_DIAMETER / 2
        gap = CAPTION_GAP
        candidates = (
            (x, y - radius - gap - height / 2),
            (x, y + radius + gap + height / 2),
            (x + radius + gap + width / 2, y),
            (x - radius - gap - width / 2, y),
        )
        center = candidates[0]
        for cx, cy in candidates:
            box = (cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2)
            if not any(_overlaps(box, other) for other in self._occupied):
                center = (cx, cy)
                break
        cx, cy = center
        self._occupied.append((cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2))
        if state.installed and state.sensors[number - 1] is SensorStatus.WET:
            fill, fg, border = palette.leak_label_bg, palette.leak_label_text, RED
        else:
            fill, fg, border = palette.label_bg, palette.text, palette.label_border
        self._canvas_pill(cx, cy, caption, fill, fg, border, self.caption_font, ("marker", f"sensor{number}"))

    # ----- датчики выбранного этажа -----

    def _redraw_sensor_panel(self) -> None:
        palette = self.palette
        canvas = self.sensor_panel
        width = canvas.winfo_width()
        state = self.building.floors[self.selected_floor]
        self.sensors_title.configure(text=tr("סטטוס גלאים בקומה {floor}", floor=state.floor))
        if width < 50:
            return
        canvas.delete("all")
        y = 0
        for number in range(1, SENSOR_COUNT + 1):
            look = sensor_look(state, number, palette)
            middle = y + SENSOR_CARD_HEIGHT / 2
            canvas.create_image(
                width / 2,
                middle,
                image=self.images.box(width, SENSOR_CARD_HEIGHT, 12, look.bg, outline=look.border, outline_width=1),
            )
            dot = look.dot
            if look.dot == RED and self.blink_on and self.alarms.is_pending(state.floor, number):
                dot = "#fca5a5"
            canvas.create_image(
                width - 22,
                middle,
                image=self.images.box(
                    12, 12, 6, dot, shadow=6, shadow_color=look.dot, shadow_alpha=150, shadow_offset=0
                ),
            )
            name = label(self.config.plan.label(number)) or t("חיישן {number}", number=number)
            canvas.create_text(
                width - 40, middle - 11, text=ui(name), anchor="e", font=(FONT_BOLD, 12), fill=palette.text
            )
            prefix = canvas.create_text(
                width - 40,
                middle + 13,
                text=tr("גלאי 0{number} · ", number=number),
                anchor="e",
                font=(FONT, 10),
                fill=palette.muted,
            )
            canvas.create_text(
                canvas.bbox(prefix)[0],
                middle + 13,
                text=ui(look.text),
                anchor="e",
                font=(FONT_BOLD, 10),
                fill=look.text_color,
            )
            y += SENSOR_CARD_HEIGHT + SENSOR_CARD_GAP

        if not state.installed:
            node, color = t("לא מותקן"), palette.muted
        elif state.online is False:
            node, color = t("אין תקשורת"), palette.off_text
        elif state.online is None:
            node, color = t("ממתין"), palette.muted
        else:
            node, color = t("מחובר"), palette.ok_text
        footer = y + 12
        caption = canvas.create_text(
            width - 4, footer, text=tr("בקר קומה:"), anchor="e", font=(FONT, 10), fill=palette.muted
        )
        canvas.create_text(
            canvas.bbox(caption)[0] - 6, footer, text=ui(node), anchor="e", font=(FONT_BOLD, 10), fill=color
        )
        details = []
        if state.heartbeat is not None:
            details.append(t("דופק {value}", value=state.heartbeat))
        if state.firmware is not None:
            details.append(t("גרסה {value}", value=state.firmware))
        canvas.create_text(4, footer, text=ui("  ·  ".join(details)), anchor="w", font=(FONT, 10), fill=palette.muted)
        i18n.mirror_canvas(canvas, width)

    # ---------- журнал ----------

    def _add_log_row(self, event: Event) -> None:
        self.log_events.insert(0, event)
        del self.log_events[MAX_LOG_ROWS:]
        self._insert_log_row(event)

    def _insert_log_row(self, event: Event) -> None:
        if event.is_alarm:
            tag = "alarm"
        elif event.kind in (EventKind.DRIED, EventKind.ONLINE, EventKind.ACK):
            tag = "good"
        else:
            tag = "info"
        message = self._fit_log_text(event.message)
        item = self.log.insert("", 0, values=(ui(message), event.timestamp.strftime("%H:%M:%S")), tags=(tag,))
        if event.floor is not None:
            self._log_floors[item] = event.floor
        for row in self.log.get_children()[MAX_LOG_ROWS:]:
            self._log_floors.pop(row, None)
            self.log.delete(row)

    def _on_log_resize(self, event: tk.Event) -> None:
        if event.width != self._log_width:
            self._log_width = event.width
            self.root.after_idle(self._refill_log)

    def _refill_log(self) -> None:
        with contextlib.suppress(tk.TclError):
            self.log.delete(*self.log.get_children())
            self._log_floors.clear()
            for event in reversed(self.log_events):
                self._insert_log_row(event)

    def _fit_log_text(self, text: str) -> str:
        """Tk обрезает длинную строку на иврите с неправильной стороны — укорачиваем сами, с «…» в конце."""
        # видимая ширина колонки: всё окно журнала минус колонка времени
        visible = self.log.winfo_width() - int(self.log.column("time", "width"))
        column = int(self.log.column("message", "width"))
        if visible <= LOG_TEXT_MARGIN:  # окно ещё не разложено — берём обычную ширину журнала
            visible = LOG_MESSAGE_WIDTH
        width = min(visible, column) - LOG_TEXT_MARGIN
        if self.log_font.measure(text) <= width:
            return text
        while text and self.log_font.measure(text + "…") > width:
            text = text[:-1]
        return text.rstrip() + "…"

    def _on_log_double_click(self, _event: tk.Event) -> None:
        selection = self.log.selection()
        if selection and selection[0] in self._log_floors:
            floor = self._log_floors[selection[0]]
            self.select_floor(floor)
            self._scroll_to_floor(floor)

    # ---------- симуляция и выход ----------

    def _sim_toggle_wet(self, sensor: int) -> None:
        if self.simulation is not None:
            self.simulation.toggle_wet(self.selected_floor, sensor)

    def _sim_toggle_online(self, floor: int) -> None:
        if self.simulation is not None:
            self.simulation.toggle_online(floor)

    def _bus(self, bus_id: int) -> BusConfig | None:
        return next((bus for bus in self.config.buses if bus.id == bus_id), None)

    def open_settings(self, tab: int = 0) -> None:
        if self.config_path is None or self.secrets is None:
            return
        if self.settings_window is not None and self.settings_window.window.winfo_exists():
            self.settings_window.window.deiconify()
            self.settings_window.window.lift()
            self.settings_window.select_tab(tab)
            return
        if not check_pin(self.root, self.config):
            return
        self.settings_window = SettingsWindow(
            self.root,
            self.palette,
            self.config_path,
            self.config,
            self.secrets,
            self._settings_saved,
            on_install_update=self.on_install_update,
            start_tab=tab,
        )

    def _check_updates_on_start(self) -> None:
        """Тихая проверка новой версии при запуске: нашлась — в шапке появляется синяя кнопка."""
        updates = self.config.updates
        if self.simulation is not None or not updates.github_repo or not updates.check_on_start:
            return

        def run() -> None:
            try:
                release = updater.check(updates.github_repo, app_paths.APP_VERSION)
            except updater.UpdateError as error:
                logger.info("Проверка обновлений не удалась: %s", error)
                return
            if release is not None:
                logger.info("Доступна новая версия %s", release.version)
                with contextlib.suppress(tk.TclError, RuntimeError):
                    self.root.after(0, lambda: self._release_found(release))

        threading.Thread(target=run, name="update-check", daemon=True).start()

    def _release_found(self, release: updater.Release) -> None:
        self.new_release = release
        self._rebuild()

    def _settings_saved(self) -> None:
        question = tr("ההגדרות נשמרו.") + "\n" + tr("להפעיל מחדש את התוכנה עכשיו כדי שייכנסו לתוקף?")
        if self.on_restart is not None and messagebox.askyesno("AltExFlood", question):
            self.on_restart()

    def _confirm_exit(self) -> None:
        if messagebox.askyesno(t("יציאה"), tr("לעצור את ניטור הנזילות?") + "\n" + tr("לאחר היציאה הבניין אינו מנוטר.")):
            self.on_exit()
            self.root.destroy()


def _overlaps(first: tuple[float, float, float, float], second: tuple[float, float, float, float]) -> bool:
    return first[0] < second[2] and second[0] < first[2] and first[1] < second[3] and second[1] < first[3]
