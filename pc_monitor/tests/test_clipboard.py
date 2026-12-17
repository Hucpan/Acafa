"""Вставка в поля при нелатинской раскладке: сочетания ловятся по коду клавиши."""

from types import SimpleNamespace

from leak_monitor import clipboard


class FakeField:
    def __init__(self) -> None:
        self.events: list[str] = []

    def event_generate(self, name: str) -> None:
        self.events.append(name)


def press(keysym: str, action: str) -> tuple[FakeField, str | None]:
    code = next(code for code, name in clipboard.KEYCODES.items() if name == action)
    field = FakeField()
    event = SimpleNamespace(keysym=keysym, keycode=code, widget=field)
    return field, clipboard.on_control_key(event)


def test_ctrl_v_in_russian_or_hebrew_layout_pastes() -> None:
    for keysym in ("Cyrillic_em", "hebrew_he"):
        field, result = press(keysym, "<<Paste>>")
        assert field.events == ["<<Paste>>"]
        assert result == "break"


def test_copy_and_cut_by_keycode() -> None:
    assert press("Cyrillic_es", "<<Copy>>")[0].events == ["<<Copy>>"]
    assert press("hebrew_samekh", "<<Cut>>")[0].events == ["<<Cut>>"]


def test_latin_layout_left_to_tk() -> None:
    field, result = press("v", "<<Paste>>")
    assert field.events == []
    assert result is None


def test_other_keys_ignored() -> None:
    field = FakeField()
    event = SimpleNamespace(keysym="Cyrillic_ka", keycode=999, widget=field)
    assert clipboard.on_control_key(event) is None
    assert field.events == []
