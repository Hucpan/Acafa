"""Уведомления дежурному: почта (SMTP) и Telegram на телефон.

Отправка идёт в отдельном потоке и никогда не тормозит окно и опрос шин.
События за короткое окно собираются в одно сообщение: если отвалится шина,
придёт одно письмо про 23 этажа, а не 23 письма. Неудачная отправка повторяется
с растущей паузой; секреты (пароль, токен) в лог не пишутся.
"""

from __future__ import annotations

import html
import json
import logging
import queue
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage

from .config import EmailConfig, NotifyConfig, TelegramConfig
from .i18n import Msg, msg, t, translate
from .state import Event, EventKind

logger = logging.getLogger(__name__)

BATCH_WINDOW_S = 3.0  # сколько ждать попутных событий перед отправкой
MAX_EVENTS_IN_MESSAGE = 25
RETRY_DELAYS_S = (5, 15, 45, 120)
NETWORK_TIMEOUT_S = 20
TELEGRAM_API = "https://api.telegram.org"
TELEGRAM_MAX_CHARS = 4000

ALARM_TITLE = "🚨 AltExFlood — אזעקה"
INFO_TITLE = "AltExFlood — עדכון"


@dataclass(frozen=True)
class SendResult:
    ok: bool
    error: str = ""


def wanted(event: Event, config: NotifyConfig) -> bool:
    """Нужно ли отправлять это событие по настройкам."""
    if event.kind is EventKind.LEAK:
        return config.on_leak
    if event.kind is EventKind.OFFLINE:
        return config.on_offline
    if event.kind in (EventKind.DRIED, EventKind.ONLINE):
        return config.on_restore
    if event.kind is EventKind.ACK:
        return config.on_ack
    return False


NOTIFY_LANGUAGE = "he"  # дежурным уведомления всегда на иврите, на каком бы языке ни было окно программы
ICONS = {
    EventKind.LEAK: "💧",
    EventKind.OFFLINE: "📡",
    EventKind.DRIED: "✅",
    EventKind.ONLINE: "✅",
    EventKind.ACK: "👤",
}


def _event_text(event: Event, code: str, rich: bool) -> str:
    """Строка события: значок, жирный этаж (в Telegram), текст и время."""
    if event.kind is EventKind.OFFLINE and event.floor is not None:
        # в журнале — число попыток и техническая причина; дежурному это не нужно
        text = translate(code, "קומה {floor}: אין תקשורת עם הבקר", floor=event.floor)
    elif isinstance(event.content, Msg):
        text = event.content.render(code)
    else:
        text = str(event.content)
    floor = translate(code, "קומה {floor}", floor=event.floor) if event.floor is not None else ""
    if rich:
        text = html.escape(text)
        if floor and text.startswith(floor):
            text = f"<b>{floor}</b>{text[len(floor) :]}"
    icon = ICONS.get(event.kind, "•")
    return f"{icon} {text}  ({event.timestamp:%H:%M:%S})"


def compose(
    events: list[Event],
    site_name: str,
    *,
    active_alarms: int | None = None,
    rich: bool = False,
    code: str = NOTIFY_LANGUAGE,
) -> tuple[str, str]:
    """Тема и текст сообщения. rich — разметка HTML для Telegram (жирный этаж), иначе обычный текст для почты.
    Тревоги — первыми."""
    ordered = sorted(events, key=lambda event: (not event.is_alarm, event.timestamp))
    alarms = any(event.is_alarm for event in ordered)
    title = translate(code, ALARM_TITLE if alarms else INFO_TITLE)
    subject = f"{title} — {site_name}" if site_name else title

    def escape(text: str) -> str:
        return html.escape(text) if rich else text

    lines = [f"<b>{escape(title)}</b>" if rich else title]
    if site_name:
        lines.append(f"🏢 {escape(site_name)}")
    if ordered:
        lines.append(f"🕒 {ordered[0].timestamp:%d/%m/%Y}")
    lines.append("")
    lines.extend(_event_text(event, code, rich) for event in ordered[:MAX_EVENTS_IN_MESSAGE])
    hidden = len(ordered) - MAX_EVENTS_IN_MESSAGE
    if hidden > 0:
        lines.append(escape(translate(code, "ועוד {hidden} אירועים — ראו ביומן התוכנה", hidden=hidden)))
    if alarms:
        lines += ["", "⚠️ " + escape(translate(code, "יש לבדוק במקום ולאשר את האזעקה בעמדת הבקרה."))]
    if active_alarms:
        lines.append(escape(translate(code, "התראות פעילות במערכת: {count}", count=active_alarms)))
    return subject, "\n".join(lines)


def sample_alarm(site_name: str) -> str:
    """Пример настоящей тревоги для тестового сообщения — в том виде, как его получит дежурный."""
    now = datetime.now().replace(microsecond=0)
    sensor = msg("חיישן {number} ({label})", number=2, label=msg("לובי מעליות מזרח"))
    events = [
        Event(now, EventKind.LEAK, 34, 2, msg("קומה {floor}, {sensor}: נזילת מים!", floor=34, sensor=sensor)),
        Event(now, EventKind.OFFLINE, 57, None, msg("קומה {floor}: אין תקשורת עם הבקר", floor=57)),
    ]
    return compose(events, site_name, active_alarms=2, rich=True)[1]


def send_email(config: EmailConfig, password: str, subject: str, body: str) -> SendResult:
    if not (config.smtp_host and config.recipients):
        return SendResult(False, t("לא הוגדרו שרת SMTP או נמענים"))
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config.sender or config.username
    message["To"] = ", ".join(config.recipients)
    message.set_content(body, charset="utf-8")
    context = ssl.create_default_context()
    try:
        if config.security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                config.smtp_host, config.smtp_port, timeout=NETWORK_TIMEOUT_S, context=context
            )
        else:
            server = smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=NETWORK_TIMEOUT_S)
        with server:
            if config.security == "starttls":
                server.starttls(context=context)
            if config.username:
                server.login(config.username, password)
            server.send_message(message)
    except (smtplib.SMTPException, OSError) as error:
        return SendResult(False, f"{type(error).__name__}: {error}")
    return SendResult(True)


def _telegram_call(token: str, method: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        f"{TELEGRAM_API}/bot{token}/{method}", data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=NETWORK_TIMEOUT_S) as response:
        return json.loads(response.read().decode("utf-8"))


def _telegram_error(error: Exception) -> str:
    # в тексте URLError/HTTPError нет адреса с токеном, но описание берём только безопасное
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, urllib.error.URLError):
        return t("אין חיבור: {reason}", reason=error.reason)
    return type(error).__name__


def send_telegram(config: TelegramConfig, token: str, text: str, *, rich: bool = False) -> SendResult:
    if not (token and config.chat_ids):
        return SendResult(False, t("לא הוגדרו טוקן של הבוט או Chat ID"))
    errors = []
    for chat_id in config.chat_ids:
        try:
            payload: dict[str, object] = {"chat_id": chat_id, "text": text[:TELEGRAM_MAX_CHARS]}
            if rich:
                payload["parse_mode"] = "HTML"
            _telegram_call(token, "sendMessage", payload)
        except (urllib.error.URLError, OSError, ValueError) as error:
            errors.append(f"{chat_id}: {_telegram_error(error)}")
    return SendResult(not errors, "; ".join(errors))


def telegram_find_chats(token: str) -> tuple[list[tuple[str, str]], str]:
    """Чаты, которые написали боту: [(chat_id, имя)], ошибка. Нужно, чтобы дежурный сначала написал боту."""
    try:
        reply = _telegram_call(token, "getUpdates")
    except (urllib.error.URLError, OSError, ValueError) as error:
        return [], _telegram_error(error)
    chats: dict[str, str] = {}
    for update in reply.get("result", []):
        chat = (update.get("message") or update.get("my_chat_member") or {}).get("chat", {})
        if "id" in chat:
            name = chat.get("title") or " ".join(filter(None, [chat.get("first_name"), chat.get("last_name")]))
            chats[str(chat["id"])] = name or chat.get("username", "")
    return list(chats.items()), ""


def telegram_bot_name(token: str) -> str:
    """@имя бота, которому принадлежит токен, или пустая строка: подсказка, кому писать."""
    try:
        username = _telegram_call(token, "getMe").get("result", {}).get("username", "")
    except (urllib.error.URLError, OSError, ValueError):
        return ""
    return f"@{username}" if username else ""


class Notifier:
    """Очередь уведомлений с отправкой в фоновом потоке."""

    def __init__(self, config: NotifyConfig, secrets: Callable[[], dict[str, str]]) -> None:
        self.config = config
        self._secrets = secrets
        # сколько тревог активно сейчас — даёт главное окно; читается в момент отправки
        self.active_alarms: Callable[[], int] = lambda: 0
        self._queue: queue.Queue[Event | None] = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="notifier", daemon=True)
        self._thread.start()

    @property
    def active(self) -> bool:
        return self.config.email.enabled or self.config.telegram.enabled

    def submit(self, events: list[Event]) -> None:
        if not self.active:
            return
        for event in events:
            if wanted(event, self.config):
                self._queue.put(event)

    def close(self) -> None:
        self._queue.put(None)

    def _loop(self) -> None:
        while True:
            first = self._queue.get()
            if first is None:
                return
            batch = [first]
            deadline = time.monotonic() + BATCH_WINDOW_S
            while (left := deadline - time.monotonic()) > 0:
                try:
                    item = self._queue.get(timeout=left)
                except queue.Empty:
                    break
                if item is None:
                    self._deliver(batch)
                    return
                batch.append(item)
            self._deliver(batch)

    def _deliver(self, batch: list[Event]) -> None:
        active = self.active_alarms()
        subject, body = compose(batch, self.config.site_name, active_alarms=active)
        _, rich_body = compose(batch, self.config.site_name, active_alarms=active, rich=True)
        channels: list[tuple[str, Callable[[], SendResult]]] = []
        secrets = self._secrets()
        if self.config.email.enabled:
            password = secrets.get("email_password", "")
            channels.append(("email", lambda: send_email(self.config.email, password, subject, body)))
        if self.config.telegram.enabled:
            token = secrets.get("telegram_token", "")
            channels.append(("telegram", lambda: send_telegram(self.config.telegram, token, rich_body, rich=True)))
        for name, send in channels:  # каналы независимы: сбой почты не задерживает Telegram
            threading.Thread(
                target=self._with_retries, args=(name, send, len(batch)), name=f"notify-{name}", daemon=True
            ).start()

    @staticmethod
    def _with_retries(name: str, send: Callable[[], SendResult], count: int) -> None:
        for attempt, delay in enumerate((0, *RETRY_DELAYS_S)):
            if delay:
                time.sleep(delay)
            result = send()
            if result.ok:
                logger.info("Уведомление (%s) отправлено: событий %d", name, count)
                return
            logger.warning("Уведомление (%s) не отправлено, попытка %d: %s", name, attempt + 1, result.error)
        logger.error("Уведомление (%s) не отправлено после всех попыток", name)
