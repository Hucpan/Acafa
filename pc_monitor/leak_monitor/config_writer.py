"""Запись config.toml из окна настроек.

tomllib умеет только читать, поэтому здесь свой небольшой писатель TOML для словаря конфига
(строки, числа, флаги, списки, вложенные таблицы и массивы таблиц). Перед записью новый
конфиг проверяется тем же load_config; старый файл сохраняется как config.toml.bak.
"""

from __future__ import annotations

import shutil
import tempfile
import tomllib
from pathlib import Path

from .config import AppConfig, load_config

HEADER = (
    "# Настройки AltExFlood. Файл переписывается окном «הגדרות» в программе.\n"
    "# Пароль почты и токен Telegram здесь не хранятся — они в secrets.dat (зашифрованы Windows).\n"
)


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    raise TypeError(f"Нельзя записать в TOML: {type(value).__name__}")


def _is_table_array(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) for item in value)


def _table(lines: list[str], prefix: str, table: dict) -> None:
    for key, value in table.items():
        if not isinstance(value, dict) and not _is_table_array(value):
            lines.append(f"{key} = {_value(value)}")
    for key, value in table.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            lines.extend(["", f"[{name}]"])
            _table(lines, name, value)
        elif _is_table_array(value):
            for item in value:
                lines.extend(["", f"[[{name}]]"])
                _table(lines, name, item)


def dumps(data: dict) -> str:
    lines: list[str] = []
    _table(lines, "", data)
    return HEADER + "\n".join(lines).lstrip("\n") + "\n"


def read_raw(path: Path) -> dict:
    with path.open("rb") as file:
        return tomllib.load(file)


def save(path: Path, data: dict) -> AppConfig:
    """Проверить и записать конфиг. Ошибку (ConfigError, ValueError…) отдаёт наверх, файл не трогая."""
    text = dumps(data)
    with tempfile.TemporaryDirectory() as folder:
        trial = Path(folder) / path.name
        trial.write_text(text, encoding="utf-8")
        load_config(trial)  # проверка: относительные пути тут неважны
    if path.exists():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return load_config(path)
