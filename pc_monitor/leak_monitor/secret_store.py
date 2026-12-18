"""Пароль почты и токен Telegram-бота: хранятся отдельно от config.toml, зашифрованными.

Шифрует Windows (DPAPI, ключ компьютера): файл secrets.dat нельзя прочитать,
скопировав его на другой компьютер. В config.toml, логи и журнал секреты не попадают.
"""

from __future__ import annotations

import ctypes
import json
import logging
import sys
from ctypes import wintypes
from pathlib import Path

from .i18n import t

logger = logging.getLogger(__name__)

SECRETS_FILE = "secrets.dat"
EMAIL_PASSWORD = "email_password"
TELEGRAM_TOKEN = "telegram_token"


def risco_code_key(bus_id: int) -> str:
    """Код доступа к панели RISCO канала bus_id."""
    return f"risco_code_{bus_id}"


_CRYPTPROTECT_UI_FORBIDDEN = 0x01
_CRYPTPROTECT_LOCAL_MACHINE = 0x04  # расшифровать может любой пользователь этого компьютера (служба, дежурный)
_ENTROPY = b"AltEx-leak-monitor"  # не менять: иначе не прочитаются уже сохранённые секреты


class SecretStoreError(RuntimeError):
    """Не удалось зашифровать или прочитать секреты."""


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_Blob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _dpapi(data: bytes, protect: bool) -> bytes:
    if sys.platform != "win32":
        raise SecretStoreError(t("שמירת סיסמאות נתמכת רק ב-Windows"))
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    source, _keep = _blob(data)
    entropy, _keep_entropy = _blob(_ENTROPY)
    result = _Blob()
    flags = _CRYPTPROTECT_UI_FORBIDDEN | _CRYPTPROTECT_LOCAL_MACHINE
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(source), None, ctypes.byref(entropy), None, None, flags, ctypes.byref(result)
        )
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(source), None, ctypes.byref(entropy), None, None, flags, ctypes.byref(result)
        )
    if not ok:
        raise SecretStoreError(f"DPAPI error {kernel32.GetLastError()}")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)


class SecretStore:
    def __init__(self, directory: Path) -> None:
        self.path = directory / SECRETS_FILE

    def load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(_dpapi(self.path.read_bytes(), protect=False).decode("utf-8"))
        except (SecretStoreError, OSError, ValueError):
            logger.exception("Не удалось прочитать %s — секреты нужно ввести заново", self.path)
            return {}

    def get(self, name: str) -> str:
        return self.load().get(name, "")

    def update(self, values: dict[str, str]) -> None:
        """Записать секреты; пустая строка удаляет значение."""
        data = self.load()
        for name, value in values.items():
            if value:
                data[name] = value
            else:
                data.pop(name, None)
        encrypted = _dpapi(json.dumps(data).encode("utf-8"), protect=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_bytes(encrypted)
        temporary.replace(self.path)
