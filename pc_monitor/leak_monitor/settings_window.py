"""Окно «הגדרות»: COM-порты и этажи, названия датчиков, уведомления (почта, Telegram), общие параметры.

Меняет config.toml (через config_writer) и secrets.dat (пароль почты, токен бота).
Опрос шин читает настройки при запуске, поэтому после сохранения программа предлагает перезапуск.
Тексты — на языке программы; в иврите окно справа налево, в английском и русском — зеркально.
Вкладки — овальные кнопки над белой карточкой.
"""

from __future__ import annotations

import contextlib
import hashlib
import html
import logging
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from . import app_paths, config_writer, i18n, notify, updater
from .config import EMAIL_SECURITY, AppConfig, ConfigError, EmailConfig, TelegramConfig
from .i18n import t, tr, ui
from .models import SENSOR_COUNT
from .secret_store import EMAIL_PASSWORD, TELEGRAM_TOKEN, SecretStore, SecretStoreError
from .theme import FONT, FONT_BOLD, Palette
from .widgets import Card, Pill

logger = logging.getLogger(__name__)

PIN_SALT = "AltEx:"  # не менять: иначе не подойдёт уже сохранённый код доступа
PORT_SEPARATOR = " — "
WINDOW_SIZE = "860x720"
FIELD_WIDTH = 34
SHORT_WIDTH = 10
SAVED_SECRET_HINT = "נשמר ✓ (השאר ריק כדי לא לשנות)"
TAB_COLOR = "#2563eb"
SPARE_COLUMN = 9  # пустая колонка-распорка справа (для раскладки слева направо)


def pin_hash(pin: str) -> str:
    return hashlib.sha256((PIN_SALT + pin).encode("utf-8")).hexdigest()


def check_pin(parent: tk.Misc, config: AppConfig) -> bool:
    """Спросить код доступа, если он задан."""
    if not config.access.pin_hash:
        return True
    pin = simpledialog.askstring("AltExFlood", tr("קוד גישה להגדרות:"), show="*", parent=parent)
    if pin is None:
        return False
    if pin_hash(pin) == config.access.pin_hash:
        return True
    messagebox.showerror("AltExFlood", tr("קוד שגוי."), parent=parent)
    return False


def split_floors(text: str) -> list[str]:
    """«1-23, 25» → ["1-23", "25"]."""
    return [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]


def join_floors(items: object) -> str:
    values = items if isinstance(items, list) else [items]
    return ", ".join(str(item) for item in values)


def list_com_ports() -> list[str]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    return [f"{port.device}{PORT_SEPARATOR}{port.description}" for port in sorted(list_ports.comports())]


def port_name(text: str) -> str:
    return text.split(PORT_SEPARATOR, 1)[0].strip()


class SettingsWindow:
    def __init__(
        self,
        root: tk.Tk,
        palette: Palette,
        config_path: Path,
        config: AppConfig,
        secrets: SecretStore,
        on_saved: Callable[[], None],
        on_install_update: Callable[[Path], None] | None = None,
        start_tab: int = 0,
    ) -> None:
        self.root = root
        self.on_install_update = on_install_update
        self.release: updater.Release | None = None  # найденная новая версия
        self.palette = palette
        self.config_path = config_path
        self.config = config
        self.secrets = secrets
        self.on_saved = on_saved
        self.raw = config_writer.read_raw(config_path)
        self.stored_secrets = secrets.load()

        self.rtl = i18n.is_rtl()
        self.anchor = i18n.anchor_start()
        self.start, self.end = i18n.side_start(), i18n.side_end()
        self.window = tk.Toplevel(root)
        self.window.title(f"AltExFlood — {t('הגדרות')}")
        self.window.geometry(WINDOW_SIZE)
        self.window.minsize(760, 600)
        self.window.configure(bg=palette.app_bg)
        # без grab_set: пока открыты настройки, окно тревоги и кнопка «השתק» должны нажиматься
        self.window.transient(root)
        self._style()

        # вкладки — овальные кнопки; первая по смыслу — со стороны начала чтения
        tabs_bar = tk.Frame(self.window, bg=palette.app_bg)
        tabs_bar.pack(fill="x", padx=18, pady=(16, 4))
        card = Card(self.window, palette=palette, padding=4)
        card.pack(fill="both", expand=True, padx=4)
        tabs = [
            ("ערוצים וקומות", self._build_buses),
            ("חיישנים", self._build_sensors),
            ("התראות לטלפון ולמייל", self._build_notify),
            ("כללי", self._build_general),
        ]
        self.tab_buttons: list[Pill] = []
        self.tab_frames: list[tk.Frame] = []
        for index, (title, build) in enumerate(tabs):
            frame = tk.Frame(card.body, bg=palette.panel)
            build(frame)
            button = Pill(
                tabs_bar,
                tr(title),
                command=lambda index=index: self.select_tab(index),
                parent_bg=palette.app_bg,
                height=38,
                padx=20,
                font=(FONT_BOLD, 11),
            )
            button.pack(side=self.start, padx=4)
            self.tab_buttons.append(button)
            self.tab_frames.append(frame)
        self.select_tab(start_tab)

        bar = tk.Frame(self.window, bg=palette.app_bg)
        bar.pack(fill="x", padx=16, pady=(4, 14))
        Pill(
            bar,
            tr("שמירה"),
            command=self._save,
            color="#2563eb",
            hover_color="#1d4ed8",
            parent_bg=palette.app_bg,
            height=38,
            font=(FONT_BOLD, 12),
        ).pack(side=self.start, padx=4)
        Pill(
            bar,
            tr("ביטול"),
            command=self.window.destroy,
            color=palette.button_bg,
            hover_color=palette.button_hover,
            text_color=palette.text,
            outline=palette.panel_border,
            parent_bg=palette.app_bg,
            height=38,
            font=(FONT, 12),
        ).pack(side=self.start, padx=4)
        tk.Label(
            bar,
            text=tr("השינויים ייכנסו לתוקף לאחר הפעלה מחדש של התוכנה"),
            font=(FONT, 9),
            fg=palette.faint,
            bg=palette.app_bg,
        ).pack(side=self.end)

    def select_tab(self, index: int) -> None:
        palette = self.palette
        for number, (button, frame) in enumerate(zip(self.tab_buttons, self.tab_frames, strict=True)):
            if number == index:
                button.set(color=TAB_COLOR, text_color="white", outline="")
                frame.pack(fill="both", expand=True)
            else:
                button.set(
                    color=palette.button_bg,
                    hover_color=palette.button_hover,
                    text_color=palette.muted,
                    outline=palette.panel_border,
                )
                frame.pack_forget()

    def _col(self, logical: int, count: int) -> int:
        """Номер колонки сетки: логическая 0 — со стороны начала чтения."""
        return count - 1 - logical if self.rtl else logical

    # ---------- оформление и общие элементы ----------

    def _style(self) -> None:
        palette = self.palette
        style = ttk.Style(self.window)
        style.configure(
            "Settings.TCombobox",
            fieldbackground=palette.row,
            background=palette.row,
            foreground=palette.text,
            arrowcolor=palette.muted,
            bordercolor=palette.panel_border,
            lightcolor=palette.row,
            darkcolor=palette.row,
        )
        style.map("Settings.TCombobox", fieldbackground=[("readonly", palette.row)])
        self.window.option_add("*TCombobox*Listbox.background", palette.row)
        self.window.option_add("*TCombobox*Listbox.foreground", palette.text)

    def _scrollable(self, tab: tk.Frame) -> tk.Frame:
        """Вкладка с прокруткой: содержимое кладётся в возвращённую рамку."""
        palette = self.palette
        canvas = tk.Canvas(tab, bg=palette.panel, highlightthickness=0)
        scroll = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview, style="Log.Vertical.TScrollbar")
        inner = tk.Frame(canvas, bg=palette.panel)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        window = canvas.create_window(0, 0, window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window, width=event.width))
        wheel = lambda event: canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")  # noqa: E731
        canvas.bind("<Enter>", lambda _e: self.window.bind_all("<MouseWheel>", wheel))
        canvas.bind("<Leave>", lambda _e: self.window.unbind_all("<MouseWheel>"))
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side=self.end, fill="y")
        canvas.pack(side=self.end, fill="both", expand=True)
        return inner

    def _section(self, parent: tk.Misc, title: str, *notes: str) -> tk.Frame:
        """Заголовок раздела и пояснения. Каждое пояснение — своя строка: Tk плохо переносит иврит."""
        palette = self.palette
        tk.Label(
            parent, text=tr(title), font=(FONT_BOLD, 13), fg=palette.text, bg=palette.panel, anchor=self.anchor
        ).pack(fill="x", padx=20, pady=(16, 2))
        for note in notes:
            tk.Label(
                parent, text=tr(note), font=(FONT, 9), fg=palette.muted, bg=palette.panel, anchor=self.anchor
            ).pack(fill="x", padx=20)
        body = tk.Frame(parent, bg=palette.panel)
        body.pack(fill="x", padx=20, pady=(6, 4))
        # свободное место — со стороны конца строки
        body.columnconfigure(0 if self.rtl else SPARE_COLUMN, weight=1)
        return body

    def _entry(
        self,
        parent: tk.Misc,
        value: object = "",
        *,
        width: int = FIELD_WIDTH,
        rtl_text: bool = False,
        secret: bool = False,
    ) -> tk.Entry:
        palette = self.palette
        entry = tk.Entry(
            parent,
            width=width,
            font=(FONT, 11),
            bg=palette.row,
            fg=palette.text,
            insertbackground=palette.text,
            relief="flat",
            highlightthickness=1,
            highlightbackground=palette.panel_border,
            highlightcolor="#3b82f6",
            justify="right" if rtl_text and self.rtl else "left",
            show="•" if secret else "",
        )
        entry.insert(0, "" if value is None else str(value))
        return entry

    def _check(self, parent: tk.Misc, text: str, value: bool) -> tk.BooleanVar:
        palette = self.palette
        variable = tk.BooleanVar(value=value)
        tk.Checkbutton(
            parent,
            text=tr(text),
            variable=variable,
            font=(FONT, 11),
            fg=palette.text,
            bg=palette.panel,
            activebackground=palette.panel,
            activeforeground=palette.text,
            selectcolor=palette.row,
            anchor=self.anchor,
        ).pack(fill="x", anchor=self.anchor)
        return variable

    def _row(self, body: tk.Frame, row: int, label: str, widget: tk.Widget, hint: str = "") -> None:
        palette = self.palette
        tk.Label(
            body, text=tr(label), font=(FONT, 11), fg=palette.muted, bg=palette.panel, anchor=self.anchor, width=22
        ).grid(row=row, column=self._col(0, 3), sticky=self.anchor, padx=i18n.pad(0, 8), pady=4)
        widget.grid(row=row, column=1, sticky=self.anchor, pady=4)
        if hint:
            tk.Label(body, text=tr(hint), font=(FONT, 9), fg=palette.faint, bg=palette.panel, anchor=self.anchor).grid(
                row=row, column=self._col(2, 3), sticky=self.anchor, padx=i18n.pad(8, 0)
            )

    def _small_button(self, parent: tk.Misc, text: str, command: Callable[[], None]) -> Pill:
        palette = self.palette
        return Pill(
            parent,
            tr(text),
            command=command,
            color=palette.button_bg,
            hover_color=palette.button_hover,
            text_color=palette.text,
            outline=palette.panel_border,
            parent_bg=palette.panel,
            height=30,
            padx=14,
            font=(FONT, 10),
        )

    # ---------- вкладка «ערוצים וקומות» ----------

    def _build_buses(self, tab: tk.Frame) -> None:
        palette = self.palette
        body = self._section(
            tab,
            "ערוצי RS-485 (מתאמי USB)",
            "לכל ערוץ: הפורט של המתאם, טווח הקומות שלו והקומות שבהן כבר מותקן בקר.",
            "כותבים כך: 1-23, 25, 27-30. התוכנה שואלת רק קומות עם בקר מותקן.",
        )
        headers = ("שם הערוץ", "פורט COM", "טווח קומות", "קומות עם בקר")
        columns = len(headers) + 1  # и кнопка «בדיקה»
        for column, text in enumerate(headers):
            tk.Label(
                body, text=tr(text), font=(FONT_BOLD, 10), fg=palette.muted, bg=palette.panel, anchor=self.anchor
            ).grid(row=0, column=self._col(column, columns), sticky=self.anchor, padx=6)
        ports = list_com_ports()
        self.bus_rows: list[dict] = []
        for index, bus in enumerate(self.raw.get("buses", []), start=1):
            name = self._entry(body, bus.get("name", ""), width=12, rtl_text=True)
            current = str(bus.get("port", ""))
            values = ports if any(port_name(item) == current for item in ports) else [current, *ports]
            port = ttk.Combobox(body, values=values, width=30, style="Settings.TCombobox", font=(FONT, 10))
            port.set(next((item for item in values if port_name(item) == current), current))
            zone = self._entry(body, join_floors(bus.get("zone", "")), width=10)
            default = bus.get("zone", "")
            if "risco" in bus:  # у панели RISCO опрашиваются этажи из её таблицы зон
                default = sorted(int(floor) for floor in bus["risco"].get("floors", {}))
            installed = self._entry(body, join_floors(bus.get("installed", default)), width=18)
            for column, widget in enumerate((name, port, zone, installed)):
                widget.grid(row=index, column=self._col(column, columns), sticky=self.anchor, padx=6, pady=5)
            self._small_button(body, "בדיקה", lambda combo=port: self._test_port(port_name(combo.get()))).grid(
                row=index, column=self._col(len(headers), columns), sticky=self.anchor, padx=6
            )
            self.bus_rows.append({"bus": bus, "name": name, "port": port, "zone": zone, "installed": installed})

        actions = tk.Frame(tab, bg=palette.panel)
        actions.pack(fill="x", padx=20, pady=6)
        self._small_button(actions, "רענון רשימת הפורטים", self._refresh_ports).pack(side=self.start)
        tk.Label(
            actions,
            text=tr("לא מוצא את המתאם? חבר אותו ולחץ רענון. מספר הפורט מופיע גם במנהל ההתקנים."),
            font=(FONT, 9),
            fg=palette.faint,
            bg=palette.panel,
        ).pack(side=self.start, padx=10)

        body = self._section(tab, "תקשורת")
        polling = self.raw.get("polling", {})
        self.baudrate = ttk.Combobox(
            body,
            values=["9600", "19200", "38400", "57600", "115200"],
            width=SHORT_WIDTH,
            style="Settings.TCombobox",
            font=(FONT, 10),
        )
        self.baudrate.set(str(polling.get("baudrate", 19200)))
        self._row(body, 0, "מהירות (baud)", self.baudrate, "חייב להיות זהה לקושחה של הבקרים")
        self.timeout = self._entry(body, polling.get("response_timeout_s", 0.3), width=SHORT_WIDTH)
        self._row(body, 1, "המתנה לתשובה (שניות)", self.timeout)
        self.interval = self._entry(body, polling.get("poll_interval_s", 1.0), width=SHORT_WIDTH)
        self._row(body, 2, "סבב שאילתה (שניות)", self.interval)
        self.failures = self._entry(body, polling.get("offline_after_failures", 3), width=SHORT_WIDTH)
        self._row(body, 3, "«אין תקשורת» אחרי", self.failures, "תשובות חסרות ברצף")

    def _refresh_ports(self) -> None:
        ports = list_com_ports()
        for row in self.bus_rows:
            current = row["port"].get()
            row["port"].configure(values=ports or [current])
        if not ports:
            messagebox.showinfo("AltExFlood", tr("לא נמצאו פורטי COM במחשב."), parent=self.window)

    def _test_port(self, port: str) -> None:
        try:
            import serial

            with serial.Serial(port, timeout=0.2):
                pass
        except Exception as error:  # noqa: BLE001 — показываем любую причину техникy
            text = str(error)
            if "PermissionError" in text or "Access is denied" in text:
                text = t("הפורט תפוס — ייתכן שהתוכנה עצמה כבר משתמשת בו (זה תקין).")
            messagebox.showwarning("AltExFlood", ui(f"{port}: {text}"), parent=self.window)
            return
        messagebox.showinfo("AltExFlood", tr("{port}: הפורט קיים ופנוי.", port=port), parent=self.window)

    # ---------- вкладка «חיישנים» ----------

    def _build_sensors(self, tab: tk.Frame) -> None:
        body = self._section(
            tab,
            "שמות הגלאים",
            "השמות מופיעים על תוכנית הקומה, בחלון האזעקה, ביומן ובהתראות.",
            "מספר הגלאי הוא מספר הכניסה בבקר הקומה.",
        )
        sensors = {int(item["number"]): item for item in self.raw.get("plan", {}).get("sensors", [])}
        self.sensor_labels: dict[int, tk.Entry] = {}
        for number in range(1, SENSOR_COUNT + 1):
            entry = self._entry(body, sensors.get(number, {}).get("label", ""), rtl_text=True)
            self._row(body, number, t("גלאי {number}", number=number), entry)
            self.sensor_labels[number] = entry

    # ---------- вкладка «התראות» ----------

    def _build_notify(self, tab: tk.Frame) -> None:
        palette = self.palette
        notify_raw = self.raw.get("notify", {})
        email_raw = notify_raw.get("email", {})
        telegram_raw = notify_raw.get("telegram", {})

        inner = self._scrollable(tab)

        body = self._section(inner, "מה לשלוח")
        self.site_name = self._entry(body, notify_raw.get("site_name", ""), rtl_text=True)
        self._row(body, 0, "שם הבניין / האתר", self.site_name, "יופיע בכותרת ההודעה")
        flags = tk.Frame(inner, bg=palette.panel)
        flags.pack(fill="x", padx=20)
        self.on_leak = self._check(flags, "נזילת מים", notify_raw.get("on_leak", True))
        self.on_offline = self._check(flags, "אין תקשורת עם בקר", notify_raw.get("on_offline", True))
        self.on_restore = self._check(
            flags, "חזרה למצב תקין (התייבש, התקשורת חזרה)", notify_raw.get("on_restore", False)
        )
        self.on_ack = self._check(flags, "התורן אישר אזעקה", notify_raw.get("on_ack", False))

        body = self._section(
            inner,
            "Telegram — הודעה לטלפון",
            "א. בטלגרם יוצרים בוט חדש דרך הבוט הרשמי BotFather",
            "ב. מעתיקים את הטוקן שהתקבל ומדביקים אותו כאן",
            "ג. כל מי שצריך לקבל התראות שולח לבוט החדש הודעה כלשהי",
            "ד. לוחצים על כפתור מציאת הצ'אטים, ואחר כך על «שמירה»",
        )
        self.telegram_enabled = tk.BooleanVar(value=telegram_raw.get("enabled", False))
        tk.Checkbutton(
            body,
            text=tr("שליחה לטלגרם פעילה"),
            variable=self.telegram_enabled,
            font=(FONT_BOLD, 11),
            fg=palette.text,
            bg=palette.panel,
            activebackground=palette.panel,
            selectcolor=palette.row,
        ).grid(row=0, column=1 if self.rtl else 0, columnspan=2, sticky=self.anchor)
        self.telegram_token = self._entry(body, "", secret=True)
        hint = SAVED_SECRET_HINT if self.stored_secrets.get(TELEGRAM_TOKEN) else ""
        self._row(body, 1, "טוקן הבוט", self.telegram_token, hint)
        self.chat_ids = self._entry(body, ", ".join(map(str, telegram_raw.get("chat_ids", []))))
        self._row(body, 2, "Chat ID", self.chat_ids, "כמה מספרים — מפרידים בפסיק")
        buttons = tk.Frame(body, bg=palette.panel)
        buttons.grid(row=3, column=1 if self.rtl else 0, columnspan=2, sticky=self.anchor, pady=4)
        self._small_button(buttons, "מצא Chat ID", self._find_chats).pack(side=self.start, padx=4)
        self._small_button(buttons, "שלח הודעת בדיקה", self._test_telegram).pack(side=self.start, padx=4)

        body = self._section(
            inner, "דואר אלקטרוני (SMTP)", "בחשבון ג'ימייל משתמשים ב«סיסמת אפליקציה», לא בסיסמה הרגילה"
        )
        self.email_enabled = tk.BooleanVar(value=email_raw.get("enabled", False))
        tk.Checkbutton(
            body,
            text=tr("שליחת מייל פעילה"),
            variable=self.email_enabled,
            font=(FONT_BOLD, 11),
            fg=palette.text,
            bg=palette.panel,
            activebackground=palette.panel,
            selectcolor=palette.row,
        ).grid(row=0, column=1 if self.rtl else 0, columnspan=2, sticky=self.anchor)
        self.smtp_host = self._entry(body, email_raw.get("smtp_host", ""))
        self._row(body, 1, "שרת SMTP", self.smtp_host, "לדוגמה smtp.gmail.com")
        self.smtp_port = self._entry(body, email_raw.get("smtp_port", 587), width=SHORT_WIDTH)
        self._row(body, 2, "פורט", self.smtp_port, "587 = STARTTLS, 465 = SSL")
        self.security = ttk.Combobox(
            body, values=list(EMAIL_SECURITY), width=SHORT_WIDTH, state="readonly", style="Settings.TCombobox"
        )
        self.security.set(email_raw.get("security", "starttls"))
        self._row(body, 3, "הצפנה", self.security)
        self.smtp_user = self._entry(body, email_raw.get("username", ""))
        self._row(body, 4, "שם משתמש", self.smtp_user)
        self.smtp_password = self._entry(body, "", secret=True)
        hint = SAVED_SECRET_HINT if self.stored_secrets.get(EMAIL_PASSWORD) else ""
        self._row(body, 5, "סיסמה", self.smtp_password, hint)
        self.sender = self._entry(body, email_raw.get("sender", ""))
        self._row(body, 6, "כתובת השולח", self.sender, "ריק = שם המשתמש")
        self.recipients = self._entry(body, ", ".join(email_raw.get("recipients", [])))
        self._row(body, 7, "נמענים (בפסיק)", self.recipients)
        self._small_button(body, "שלח מייל בדיקה", self._test_email).grid(row=8, column=1, sticky=self.anchor, pady=6)

    def _email_form(self) -> EmailConfig:
        return EmailConfig(
            enabled=self.email_enabled.get(),
            smtp_host=self.smtp_host.get().strip(),
            smtp_port=int(self.smtp_port.get() or 587),
            security=self.security.get(),
            username=self.smtp_user.get().strip(),
            sender=self.sender.get().strip(),
            recipients=tuple(split_floors(self.recipients.get())),
        )

    def _telegram_form(self) -> TelegramConfig:
        return TelegramConfig(enabled=self.telegram_enabled.get(), chat_ids=tuple(split_floors(self.chat_ids.get())))

    def _secret(self, entry: tk.Entry, name: str) -> str:
        return entry.get().strip() or self.stored_secrets.get(name, "")

    def _in_background(self, work: Callable[[], str], title: str) -> None:
        """Сеть — в фоне, чтобы окно не зависало; результат — сообщением."""

        def run() -> None:
            text = work()
            with contextlib.suppress(tk.TclError):
                self.window.after(0, lambda: messagebox.showinfo(title, ui(text), parent=self.window))

        threading.Thread(target=run, name="settings-test", daemon=True).start()

    def _test_email(self) -> None:
        try:
            email = self._email_form()
        except ValueError:
            messagebox.showerror("AltExFlood", tr("פורט SMTP חייב להיות מספר."), parent=self.window)
            return
        password = self._secret(self.smtp_password, EMAIL_PASSWORD)
        subject, body = t("AltExFlood — הודעת בדיקה"), t("זוהי הודעת בדיקה ממערכת ניטור הנזילות AltExFlood.")

        def work() -> str:
            result = notify.send_email(email, password, subject, body)
            return t("המייל נשלח בהצלחה.") if result.ok else t("שליחה נכשלה: {error}", error=result.error)

        self._in_background(work, t("AltExFlood — מייל"))

    def _test_telegram(self) -> None:
        telegram = self._telegram_form()
        token = self._secret(self.telegram_token, TELEGRAM_TOKEN)
        site_name = self.site_name.get().strip()

        def work() -> str:
            # заголовок — на языке окна, пример тревоги — на иврите, как его увидит дежурный
            text = "\n".join(
                [
                    html.escape(t("AltExFlood — הודעת בדיקה ✅")),
                    "",
                    html.escape(t("כך תיראה התראה אמיתית (דוגמה):")),
                    "",
                    notify.sample_alarm(site_name),
                ]
            )
            result = notify.send_telegram(telegram, token, text, rich=True)
            return t("ההודעה נשלחה לטלגרם.") if result.ok else t("שליחה נכשלה: {error}", error=result.error)

        self._in_background(work, "AltExFlood — Telegram")

    def _find_chats(self) -> None:
        token = self._secret(self.telegram_token, TELEGRAM_TOKEN)
        if not token:
            messagebox.showwarning("AltExFlood", tr("קודם הזינו את טוקן הבוט."), parent=self.window)
            return

        def run() -> None:
            chats, error = notify.telegram_find_chats(token)
            bot = "" if chats or error else notify.telegram_bot_name(token)
            self.window.after(0, lambda: self._chats_found(chats, error, bot))

        threading.Thread(target=run, name="telegram-chats", daemon=True).start()

    def _chats_found(self, chats: list[tuple[str, str]], error: str, bot: str = "") -> None:
        if error:
            messagebox.showerror("AltExFlood", tr("שגיאה: {error}", error=error), parent=self.window)
            return
        if not chats:
            text = (
                tr("לא נמצאו צ'אטים. הטוקן שייך לבוט {bot} — שלחו הודעה לבוט הזה ונסו שוב.", bot=bot)
                if bot
                else tr("לא נמצאו צ'אטים. שלחו לבוט הודעה מהטלפון ונסו שוב.")
            )
            messagebox.showinfo("AltExFlood", text, parent=self.window)
            return
        known = split_floors(self.chat_ids.get())
        for chat_id, _name in chats:
            if chat_id not in known:
                known.append(chat_id)
        self.chat_ids.delete(0, "end")
        self.chat_ids.insert(0, ", ".join(known))
        names = "\n".join(f"{chat_id} — {name}" for chat_id, name in chats)
        messagebox.showinfo("AltExFlood", tr("נמצאו:") + "\n" + names, parent=self.window)

    # ---------- вкладка «כללי» ----------

    def _build_general(self, tab: tk.Frame) -> None:
        tab = self._scrollable(tab)
        self._build_updates(tab)
        alarm = self.raw.get("alarm", {})
        body = self._section(tab, "צליל אזעקה")
        self.beep_frequency = self._entry(body, alarm.get("beep_frequency_hz", 1800), width=SHORT_WIDTH)
        self._row(body, 0, "תדר (Hz)", self.beep_frequency)
        self.beep_duration = self._entry(body, alarm.get("beep_duration_ms", 400), width=SHORT_WIDTH)
        self._row(body, 1, "אורך צפצוף (ms)", self.beep_duration)
        self.beep_pause = self._entry(body, alarm.get("beep_pause_ms", 300), width=SHORT_WIDTH)
        self._row(body, 2, "הפסקה (ms)", self.beep_pause)

        body = self._section(
            tab, "קוד גישה להגדרות", "כדי שרק טכנאי יוכל לשנות הגדרות.", "השאירו ריק כדי לא לשנות את הקוד הקיים."
        )
        self.pin = self._entry(body, "", width=SHORT_WIDTH, secret=True)
        self._row(body, 0, "קוד חדש", self.pin)
        self.pin_repeat = self._entry(body, "", width=SHORT_WIDTH, secret=True)
        self._row(body, 1, "שוב את הקוד", self.pin_repeat)
        flags = tk.Frame(tab, bg=self.palette.panel)
        flags.pack(fill="x", padx=20)
        self.pin_remove = self._check(flags, "להסיר את קוד הגישה", False)

        body = self._section(tab, "קבצים")
        folder = str(self.config_path.parent)
        self._row(body, 0, "תיקיית הגדרות ויומנים", self._entry(body, folder, width=FIELD_WIDTH + 10))
        self._small_button(body, "פתח תיקייה", self._open_folder).grid(row=1, column=1, sticky=self.anchor, pady=4)

    # ---------- обновления ----------

    def _build_updates(self, tab: tk.Frame) -> None:
        updates = self.raw.get("updates", {})
        body = self._section(
            tab,
            "עדכוני תוכנה",
            "התוכנה בודקת אם יצאה גרסה חדשה, מורידה ומתקינה אותה דרך GitHub",
            "ההגדרות והיומנים נשמרים. בזמן ההתקנה (כדקה) הבניין אינו מנוטר.",
        )
        version = tk.Label(
            body, text=app_paths.APP_VERSION, font=(FONT_BOLD, 11), fg=self.palette.text, bg=self.palette.panel
        )
        self._row(body, 0, "גרסה מותקנת", version)
        self.github_repo = self._entry(body, updates.get("github_repo", ""))
        self._row(body, 1, "מאגר GitHub", self.github_repo, "בעלים/שם, למשל Hucpan/AltExFlood")
        buttons = tk.Frame(body, bg=self.palette.panel)
        buttons.grid(row=2, column=1, sticky=self.anchor, pady=4)
        self._small_button(buttons, "בדוק עדכונים", self._check_updates).pack(side=self.start, padx=(0, 6))
        self.install_button = self._small_button(buttons, "הורד והתקן", self._install_update)
        self.update_status = tk.Label(
            body,
            text="",
            font=(FONT, 10),
            fg=self.palette.muted,
            bg=self.palette.panel,
            justify="right" if self.rtl else "left",
        )
        self.update_status.grid(row=3, column=1, columnspan=2, sticky=self.anchor, pady=(2, 4))
        flags = tk.Frame(tab, bg=self.palette.panel)
        flags.pack(fill="x", padx=20)
        self.check_on_start = self._check(
            flags, "לבדוק עדכונים בכל הפעלה של התוכנה", updates.get("check_on_start", True)
        )

    def _set_update_status(self, text: str, color: str | None = None) -> None:
        with contextlib.suppress(tk.TclError):
            self.update_status.configure(text=ui(text), fg=color or self.palette.muted)

    def _check_updates(self) -> None:
        repo = self.github_repo.get().strip()
        if not repo:
            self._set_update_status(t("הזינו את שם המאגר."), self.palette.off_text)
            return
        self.install_button.pack_forget()
        self._set_update_status(t("בודק…"))

        def run() -> None:
            try:
                release = updater.check(repo, app_paths.APP_VERSION)
                error = ""
            except updater.UpdateError as failure:
                release, error = None, str(failure)
            with contextlib.suppress(tk.TclError, RuntimeError):
                self.window.after(0, lambda: self._update_checked(release, error))

        threading.Thread(target=run, name="update-check", daemon=True).start()

    def _update_checked(self, release: updater.Release | None, error: str) -> None:
        self.release = release
        if error:
            self._set_update_status(error, self.palette.leak_text)
        elif release is None:
            self._set_update_status(t("מותקנת הגרסה האחרונה ✓"), self.palette.ok_text)
        else:
            size = release.size / (1024 * 1024)
            self._set_update_status(
                t("זמינה גרסה חדשה: {version} ({size:.0f} MB)", version=release.version, size=size),
                self.palette.ok_text,
            )
            if self.on_install_update is not None:
                self.install_button.pack(side=self.start)

    def _install_update(self) -> None:
        release = self.release
        if release is None or self.on_install_update is None:
            return
        question = (
            tr("להתקין את גרסה {version}?", version=release.version)
            + "\n\n"
            + tr("התוכנה תיסגר, ההתקנה תימשך כדקה ואז התוכנה תיפתח מחדש.")
            + "\n"
            + tr("בזמן הזה הבניין אינו מנוטר.")
        )
        if not messagebox.askyesno("AltExFlood", question, parent=self.window):
            return
        self.install_button.pack_forget()
        progress = lambda done, total: self.window.after(  # noqa: E731
            0, lambda: self._set_update_status(t("מוריד… {percent}%", percent=done * 100 // max(total, 1)))
        )

        def run() -> None:
            try:
                path = updater.download(release, app_paths.updates_dir(), progress)
            except updater.UpdateError as failure:
                error = str(failure)
                with contextlib.suppress(tk.TclError, RuntimeError):
                    self.window.after(0, lambda: self._set_update_status(error, self.palette.leak_text))
                return
            with contextlib.suppress(tk.TclError, RuntimeError):
                self.window.after(0, lambda: self._run_installer(path))

        threading.Thread(target=run, name="update-download", daemon=True).start()

    def _run_installer(self, path: Path) -> None:
        self._set_update_status(t("מפעיל את ההתקנה…"))
        assert self.on_install_update is not None
        try:
            self.on_install_update(path)
        except updater.UpdateError as failure:
            self._set_update_status(str(failure), self.palette.leak_text)

    def _open_folder(self) -> None:
        import os

        with contextlib.suppress(OSError, AttributeError):
            os.startfile(self.config_path.parent)  # type: ignore[attr-defined]

    # ---------- сохранение ----------

    def _collect(self) -> tuple[dict, dict[str, str]]:
        raw = self.raw
        polling = raw.setdefault("polling", {})
        polling["baudrate"] = int(self.baudrate.get())
        polling["response_timeout_s"] = float(self.timeout.get())
        polling["poll_interval_s"] = float(self.interval.get())
        polling["offline_after_failures"] = int(self.failures.get())

        alarm = raw.setdefault("alarm", {})
        alarm["beep_frequency_hz"] = int(self.beep_frequency.get())
        alarm["beep_duration_ms"] = int(self.beep_duration.get())
        alarm["beep_pause_ms"] = int(self.beep_pause.get())

        for row in self.bus_rows:
            bus = row["bus"]
            bus["name"] = row["name"].get().strip()
            bus["port"] = port_name(row["port"].get())
            bus["zone"] = split_floors(row["zone"].get())
            bus["installed"] = split_floors(row["installed"].get())

        plan = raw.setdefault("plan", {})
        sensors = {int(item["number"]): item for item in plan.setdefault("sensors", [])}
        for number, entry in self.sensor_labels.items():
            if number in sensors:
                sensors[number]["label"] = entry.get().strip()

        email = self._email_form()
        telegram = self._telegram_form()
        raw["notify"] = {
            "site_name": self.site_name.get().strip(),
            "on_leak": self.on_leak.get(),
            "on_offline": self.on_offline.get(),
            "on_restore": self.on_restore.get(),
            "on_ack": self.on_ack.get(),
            "email": {
                "enabled": email.enabled,
                "smtp_host": email.smtp_host,
                "smtp_port": email.smtp_port,
                "security": email.security,
                "username": email.username,
                "sender": email.sender,
                "recipients": list(email.recipients),
            },
            "telegram": {"enabled": telegram.enabled, "chat_ids": list(telegram.chat_ids)},
        }

        raw["updates"] = {
            "github_repo": self.github_repo.get().strip(),
            "check_on_start": self.check_on_start.get(),
        }

        settings = raw.setdefault("settings", {})
        pin, repeat = self.pin.get(), self.pin_repeat.get()
        if self.pin_remove.get():
            settings["pin_hash"] = ""
        elif pin or repeat:
            if pin != repeat:
                raise ConfigError(t("הקודים אינם זהים"))
            settings["pin_hash"] = pin_hash(pin)

        secrets = {}
        if self.smtp_password.get().strip():
            secrets[EMAIL_PASSWORD] = self.smtp_password.get().strip()
        if self.telegram_token.get().strip():
            secrets[TELEGRAM_TOKEN] = self.telegram_token.get().strip()
        return raw, secrets

    def _save(self) -> None:
        try:
            raw, secrets = self._collect()
            config_writer.save(self.config_path, raw)
            if secrets:
                self.secrets.update(secrets)
        except (ConfigError, ValueError, KeyError) as error:
            messagebox.showerror("AltExFlood", tr("לא נשמר: {error}", error=error), parent=self.window)
            self.raw = config_writer.read_raw(self.config_path)
            return
        except (OSError, SecretStoreError) as error:
            logger.exception("Не удалось сохранить настройки")
            messagebox.showerror("AltExFlood", tr("שגיאה בשמירה: {error}", error=error), parent=self.window)
            return
        logger.info("Настройки сохранены в %s", self.config_path)
        self.window.destroy()
        self.on_saved()
