"""Тесты уведомлений, записи config.toml, шифрования секретов и помощников окна настроек."""

import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

import pytest

from leak_monitor import config_writer, notify
from leak_monitor.config import ConfigError, EmailConfig, NotifyConfig, TelegramConfig, load_config
from leak_monitor.settings_window import pin_hash, port_name, split_floors
from leak_monitor.state import Event, EventKind

PROJECT = Path(__file__).resolve().parent.parent
TS = datetime(2026, 12, 17, 10, 7, 46)


def event(kind: EventKind, floor: int = 42, text: str = "קומה 42: נזילת מים!") -> Event:
    return Event(TS, kind, floor, 1, text)


# ---------- конфиг ----------


def test_notify_defaults_when_section_missing():
    config = load_config(PROJECT / "config.building.toml")
    assert config.notify.on_leak and config.notify.on_offline
    assert not config.notify.email.enabled and not config.notify.telegram.enabled
    assert config.access.pin_hash == ""


def test_writer_round_trip_keeps_everything():
    raw = config_writer.read_raw(PROJECT / "config.building.toml")
    assert tomllib.loads(config_writer.dumps(raw)) == raw


def test_writer_saves_notify_and_backup(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text((PROJECT / "config.building.toml").read_text(encoding="utf-8"), encoding="utf-8")
    raw = config_writer.read_raw(path)
    raw["notify"] = {
        "site_name": 'מגדל "א"',
        "email": {"enabled": True, "smtp_host": "smtp.example.com", "recipients": ["a@example.com"]},
        "telegram": {"enabled": True, "chat_ids": ["12345"]},
    }
    config = config_writer.save(path, raw)
    assert config.notify.site_name == 'מגדל "א"'
    assert config.notify.email.recipients == ("a@example.com",)
    assert config.notify.telegram.chat_ids == ("12345",)
    assert (tmp_path / "config.toml.bak").exists()


def test_writer_rejects_bad_config_and_keeps_file(tmp_path):
    path = tmp_path / "config.toml"
    original = (PROJECT / "config.building.toml").read_text(encoding="utf-8")
    path.write_text(original, encoding="utf-8")
    raw = config_writer.read_raw(path)
    raw["buses"][0]["installed"] = ["1-30"]  # выходит за зону 1–23
    with pytest.raises(ConfigError):
        config_writer.save(path, raw)
    assert path.read_text(encoding="utf-8") == original


def test_bad_email_security_rejected(tmp_path):
    path = tmp_path / "config.toml"
    raw = config_writer.read_raw(PROJECT / "config.building.toml")
    raw["notify"] = {"email": {"security": "tls13"}}
    path.write_text(config_writer.dumps(raw), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


# ---------- уведомления ----------


def test_wanted_follows_flags():
    config = NotifyConfig(on_leak=True, on_offline=False, on_restore=True, on_ack=False)
    assert notify.wanted(event(EventKind.LEAK), config)
    assert not notify.wanted(event(EventKind.OFFLINE), config)
    assert notify.wanted(event(EventKind.DRIED), config)
    assert not notify.wanted(event(EventKind.ACK), config)
    assert not notify.wanted(event(EventKind.REBOOT), config)


def test_compose_puts_alarms_first_and_limits_length():
    events = [event(EventKind.DRIED, text="התייבש")] + [
        event(EventKind.OFFLINE, floor, f"קומה {floor}: אין תקשורת") for floor in range(1, 31)
    ]
    subject, body = notify.compose(events, "מגדל א", active_alarms=30)
    assert subject.startswith(notify.ALARM_TITLE) and "מגדל א" in subject
    lines = body.splitlines()
    assert lines[1] == "🏢 מגדל א"
    assert lines[4].startswith("📡 קומה 1: אין תקשורת עם הבקר")
    assert any("ועוד 6 אירועים" in line for line in lines)
    assert lines[-1] == "התראות פעילות במערכת: 30"


def test_notifications_always_hebrew_even_with_russian_window():
    from leak_monitor import i18n
    from leak_monitor.i18n import msg

    leak = Event(TS, EventKind.LEAK, 34, 2, msg("קומה {floor}, {sensor}: נזילת מים!", floor=34, sensor="X"))
    i18n.set_language("ru")
    try:
        _, body = notify.compose([leak], "", rich=True)
    finally:
        i18n.set_language("he")
    assert "💧 <b>קומה 34</b>, X: נזילת מים!" in body
    assert "Этаж" not in body


def test_rich_text_escapes_names():
    _, body = notify.compose([event(EventKind.LEAK, 3, "קומה 3, <חדר>: נזילת מים!")], "A & B", rich=True)
    assert "&lt;חדר&gt;" in body and "A &amp; B" in body and "<b>קומה 3</b>" in body


def test_notifier_batches_events_into_one_message(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "BATCH_WINDOW_S", 0.2)
    monkeypatch.setattr(
        notify,
        "send_telegram",
        lambda config, token, text, rich=False: sent.append((token, text)) or notify.SendResult(True),
    )
    config = NotifyConfig(telegram=TelegramConfig(enabled=True, chat_ids=("1",)))
    notifier = notify.Notifier(config, lambda: {"telegram_token": "T"})
    notifier.submit([event(EventKind.LEAK), event(EventKind.REBOOT), event(EventKind.OFFLINE, 7, "קומה 7")])
    deadline = time.monotonic() + 3
    while not sent and time.monotonic() < deadline:
        time.sleep(0.05)
    notifier.close()
    assert len(sent) == 1
    token, text = sent[0]
    assert token == "T" and "קומה 7" in text and "הופעל מחדש" not in text


def test_notifier_inactive_sends_nothing(monkeypatch):
    called = []
    monkeypatch.setattr(notify, "send_email", lambda *args: called.append(args))
    notifier = notify.Notifier(NotifyConfig(), dict)
    notifier.submit([event(EventKind.LEAK)])
    notifier.close()
    assert not called


def test_send_telegram_error_hides_token(monkeypatch):
    import urllib.error

    def fail(token, method, payload=None):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(notify, "_telegram_call", fail)
    result = notify.send_telegram(TelegramConfig(enabled=True, chat_ids=("1",)), "SECRET-TOKEN", "x")
    assert not result.ok and "SECRET-TOKEN" not in result.error


def test_send_email_requires_host_and_recipients():
    assert not notify.send_email(EmailConfig(enabled=True), "", "s", "b").ok


def test_send_email_uses_starttls_and_login(monkeypatch):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context):
            calls.append(("starttls",))

        def login(self, user, password):
            calls.append(("login", user, password))

        def send_message(self, message):
            calls.append(("send", message["To"], message["Subject"]))

    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    config = EmailConfig(enabled=True, smtp_host="smtp.x", username="u@x", recipients=("a@x", "b@x"))
    assert notify.send_email(config, "pw", "נושא", "גוף").ok
    assert calls == [("connect", "smtp.x", 587), ("starttls",), ("login", "u@x", "pw"), ("send", "a@x, b@x", "נושא")]


# ---------- секреты и помощники ----------


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI есть только в Windows")
def test_secret_store_round_trip(tmp_path):
    from leak_monitor.secret_store import SecretStore

    store = SecretStore(tmp_path)
    store.update({"telegram_token": "123:ABC", "email_password": "pw"})
    assert b"123:ABC" not in (tmp_path / "secrets.dat").read_bytes()
    assert SecretStore(tmp_path).load() == {"telegram_token": "123:ABC", "email_password": "pw"}
    store.update({"email_password": ""})
    assert store.load() == {"telegram_token": "123:ABC"}


def test_settings_helpers():
    assert split_floors("1-23, 25 ;27") == ["1-23", "25", "27"]
    assert port_name("COM9 — USB Serial Device (COM9)") == "COM9"
    assert pin_hash("1234") == pin_hash("1234") != pin_hash("4321")


def test_bot_name_from_get_me(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(
        notify, "_telegram_call", lambda token, method: calls.append(method) or {"result": {"username": "x_bot"}}
    )
    assert notify.telegram_bot_name("t") == "@x_bot"
    assert calls == ["getMe"]


def test_bot_name_empty_on_network_error(monkeypatch) -> None:
    def fail(token, method):
        raise OSError("offline")

    monkeypatch.setattr(notify, "_telegram_call", fail)
    assert notify.telegram_bot_name("t") == ""
