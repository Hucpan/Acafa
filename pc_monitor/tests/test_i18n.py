"""Переводы интерфейса: полнота словаря и смена языка на ходу."""

from __future__ import annotations

import ast
import re
import string
from datetime import datetime
from pathlib import Path

import pytest

from leak_monitor import i18n
from leak_monitor.config import ConfigError, parse_floors
from leak_monitor.models import NodeReading
from leak_monitor.state import Building

SOURCE = Path(__file__).resolve().parents[1] / "leak_monitor"
# служебные строки, которые не переводятся
NOT_TEXT: set[str] = set()
HEBREW = re.compile(r"[֐-׿]")


@pytest.fixture(autouse=True)
def hebrew_after_test():
    yield
    i18n.set_language("he")


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def hebrew_literals(path: Path) -> list[str]:
    """Строки на иврите в коде модуля (кроме docstring и словаря переводов)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and HEBREW.search(node.value)
        and id(node) not in docstrings
    ]


def test_every_hebrew_text_in_code_has_translations() -> None:
    missing = []
    for path in SOURCE.glob("*.py"):
        if path.name == "i18n.py":
            continue
        for text in hebrew_literals(path):
            if text not in i18n.TRANSLATIONS and text not in NOT_TEXT and not text.startswith("#"):
                missing.append(f"{path.name}: {text!r}")
    assert not missing, "\n".join(missing)


@pytest.mark.parametrize("template", list(i18n.TRANSLATIONS))
def test_translations_keep_placeholders_and_leave_hebrew(template: str) -> None:
    for text in i18n.TRANSLATIONS[template]:
        assert placeholders(text) == placeholders(template), template
        assert not HEBREW.search(text), text


def test_t_formats_and_falls_back() -> None:
    i18n.set_language("ru")
    assert i18n.t("קומה {floor}", floor=5) == "Этаж 5"
    assert i18n.t("Свой текст") == "Свой текст"
    assert i18n.label("שירותי נשים") == "Женский туалет"
    assert i18n.label("חדר שרתים") == "חדר שרתים"  # своё название — как есть
    assert i18n.label("ערוץ 4") == "Канал 4"


def test_rtl_marks_only_in_hebrew() -> None:
    assert i18n.tr("קומה {floor}", floor=1).startswith(i18n.RLM)
    i18n.set_language("en")
    assert i18n.tr("קומה {floor}", floor=1) == "Floor 1"
    assert i18n.side_start() == "left"
    assert i18n.pad(10, 0) == (10, 0)


def test_unknown_language_falls_back_to_hebrew(tmp_path: Path) -> None:
    settings = tmp_path / i18n.SETTINGS_FILE
    settings.write_text('{"language": "xx"}', encoding="utf-8")
    assert i18n.load_language(settings) == "he"
    settings.write_text('{"language": "ru"}', encoding="utf-8")
    assert i18n.load_language(settings) == "ru"
    assert i18n.load_language(tmp_path / "missing.json") == "he"


def test_event_text_follows_current_language() -> None:
    building = Building([(7, 1, True)], offline_after_failures=3, sensor_labels={2: "שירותי גברים"})
    ts = datetime(2026, 12, 17, 12, 0).astimezone()
    building.apply_reading(NodeReading(1, 7, (False, False, False, False), 1, 1, 0b0011, ts))
    events = building.apply_reading(NodeReading(1, 7, (False, True, False, False), 2, 1, 0b0011, ts))
    leak = events[-1]
    assert "שירותי גברים" in leak.message
    i18n.set_language("en")
    assert leak.message == "Floor 7, Sensor 2 (Men's restroom): water leak!"
    i18n.set_language("ru")
    assert leak.message == "Этаж 7, Датчик 2 (Мужской туалет): протечка воды!"


def test_config_errors_are_translated() -> None:
    i18n.set_language("en")
    with pytest.raises(ConfigError) as error:
        parse_floors(["5-1"])
    assert str(error.value) == "Invalid floor range: 5-1"
