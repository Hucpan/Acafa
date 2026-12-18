"""Состояние здания и логика тревог. Без GUI и без железа — покрыто тестами.

Правила:
- датчик красный, пока узел сообщает воду; высох — снова зелёный;
- тревога (звук) «защёлкивается»: звучит, пока дежурный не нажмёт «Принято»,
  даже если вода уже высохла — чтобы короткую протечку нельзя было пропустить;
- «нет связи» — после N неответов подряд (по умолчанию 3).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from .i18n import Msg, msg
from .models import SENSOR_COUNT, NodeFailure, NodeReading

HEARTBEAT_MODULO = 1 << 16  # счётчик — 16-битный регистр
HEARTBEAT_WRAP_MARGIN = 600  # переход 65535 → 0 не считаем перезагрузкой


class SensorStatus(StrEnum):
    UNKNOWN = "unknown"  # ещё нет данных
    DRY = "dry"
    WET = "wet"
    NOT_CONNECTED = "not_connected"  # бит в маске датчиков = 0


class FloorStatus(StrEnum):
    NOT_INSTALLED = "not_installed"  # узла на этаже нет — не опрашиваем
    WAITING = "waiting"  # опрос идёт, ответа ещё не было
    OK = "ok"
    LEAK = "leak"
    OFFLINE = "offline"


class EventKind(StrEnum):
    LEAK = "leak"
    DRIED = "dried"
    OFFLINE = "offline"
    ONLINE = "online"
    FIRST_CONTACT = "first_contact"
    REBOOT = "reboot"
    SENSOR_MASK = "sensor_mask"
    BUS = "bus"
    ACK = "ack"


ALARM_KINDS = frozenset({EventKind.LEAK, EventKind.OFFLINE})


@dataclass(frozen=True)
class Event:
    timestamp: datetime
    kind: EventKind
    floor: int | None
    sensor: int | None
    content: str | Msg  # Msg переводится при показе — журнал перестраивается на новом языке

    @property
    def message(self) -> str:
        return str(self.content)

    @property
    def is_alarm(self) -> bool:
        return self.kind in ALARM_KINDS

    @property
    def alarm_key(self) -> str:
        return f"{self.kind}:{self.floor}:{self.sensor}"


@dataclass
class FloorState:
    floor: int
    bus_id: int
    installed: bool
    sensors: list[SensorStatus] = field(default_factory=lambda: [SensorStatus.UNKNOWN] * SENSOR_COUNT)
    online: bool | None = None  # None — ещё не было ни ответа, ни N отказов
    consecutive_failures: int = 0
    heartbeat: int | None = None
    firmware: int | None = None
    last_seen: datetime | None = None
    last_error: str | Msg = ""

    @property
    def status(self) -> FloorStatus:
        if not self.installed:
            return FloorStatus.NOT_INSTALLED
        if SensorStatus.WET in self.sensors:
            return FloorStatus.LEAK  # вода важнее потери связи
        if self.online is False:
            return FloorStatus.OFFLINE
        if self.online is None:
            return FloorStatus.WAITING
        return FloorStatus.OK

    @property
    def wet_sensors(self) -> list[int]:
        return [index + 1 for index, status in enumerate(self.sensors) if status is SensorStatus.WET]


class Building:
    """Состояние всех этажей. Меняется только из потока GUI."""

    def __init__(
        self,
        floors: Iterable[tuple[int, int, bool]],
        offline_after_failures: int,
        sensor_labels: Mapping[int, str] | None = None,
    ) -> None:
        """floors: (этаж, номер шины, установлен ли узел)."""
        self.floors: dict[int, FloorState] = {
            floor: FloorState(floor=floor, bus_id=bus_id, installed=installed) for floor, bus_id, installed in floors
        }
        self._offline_after = offline_after_failures
        self._labels = dict(sensor_labels or {})

    def sensor_name(self, sensor: int) -> Msg:
        label = self._labels.get(sensor)
        if label:
            return msg("חיישן {number} ({label})", number=sensor, label=msg(label))
        return msg("חיישן {number}", number=sensor)

    def apply_reading(self, reading: NodeReading) -> list[Event]:
        state = self.floors.get(reading.floor)
        if state is None or not state.installed:
            return []
        events: list[Event] = []
        ts = reading.timestamp

        if state.online is False:
            events.append(
                Event(ts, EventKind.ONLINE, state.floor, None, msg("קומה {floor}: התקשורת חזרה", floor=state.floor))
            )
        elif state.online is None:
            events.append(
                Event(
                    ts,
                    EventKind.FIRST_CONTACT,
                    state.floor,
                    None,
                    msg("קומה {floor}: הבקר מחובר, גרסה {firmware}", floor=state.floor, firmware=reading.firmware)
                    if reading.firmware
                    else msg("קומה {floor}: מחובר", floor=state.floor),  # RISCO: версии узла нет
                )
            )
        if state.heartbeat is not None and _looks_like_reboot(state.heartbeat, reading.heartbeat):
            events.append(
                Event(ts, EventKind.REBOOT, state.floor, None, msg("קומה {floor}: הבקר הופעל מחדש", floor=state.floor))
            )

        state.online = True
        state.consecutive_failures = 0
        state.last_error = ""
        state.heartbeat = reading.heartbeat
        state.firmware = reading.firmware
        state.last_seen = ts

        for index in range(SENSOR_COUNT):
            events.extend(self._update_sensor(state, index, reading, ts))
        return events

    def _update_sensor(self, state: FloorState, index: int, reading: NodeReading, ts: datetime) -> list[Event]:
        connected = bool(reading.sensor_mask >> index & 1)
        wet = index < len(reading.leaks) and reading.leaks[index]
        new = SensorStatus.NOT_CONNECTED if not connected else SensorStatus.WET if wet else SensorStatus.DRY
        old = state.sensors[index]
        state.sensors[index] = new
        if new == old:
            return []

        number = index + 1
        where = {"floor": state.floor, "sensor": self.sensor_name(number)}
        if new is SensorStatus.WET:
            return [Event(ts, EventKind.LEAK, state.floor, number, msg("קומה {floor}, {sensor}: נזילת מים!", **where))]
        if old is SensorStatus.WET:
            if new is SensorStatus.DRY:
                text = msg("קומה {floor}, {sensor}: התייבש", **where)
            else:
                text = msg("קומה {floor}, {sensor}: החיישן נותק בזמן נזילה", **where)
            return [Event(ts, EventKind.DRIED, state.floor, number, text)]
        if old is not SensorStatus.UNKNOWN:
            if new is SensorStatus.NOT_CONNECTED:
                text = msg("קומה {floor}, {sensor}: נותק", **where)
            else:
                text = msg("קומה {floor}, {sensor}: חובר", **where)
            return [Event(ts, EventKind.SENSOR_MASK, state.floor, number, text)]
        return []

    def apply_failure(self, failure: NodeFailure) -> list[Event]:
        state = self.floors.get(failure.floor)
        if state is None or not state.installed:
            return []
        state.consecutive_failures += 1
        state.last_error = failure.reason
        if state.online is not False and state.consecutive_failures >= self._offline_after:
            state.online = False
            return [
                Event(
                    failure.timestamp,
                    EventKind.OFFLINE,
                    state.floor,
                    None,
                    msg(
                        "קומה {floor}: אין תקשורת ({count} פעמים ברצף: {reason})",
                        floor=state.floor,
                        count=state.consecutive_failures,
                        reason=failure.reason,
                    ),
                )
            ]
        return []

    def counts(self) -> dict[FloorStatus, int]:
        result = dict.fromkeys(FloorStatus, 0)
        for state in self.floors.values():
            result[state.status] += 1
        return result


def _looks_like_reboot(previous: int, current: int) -> bool:
    if current >= previous:
        return False
    wrapped = previous > HEARTBEAT_MODULO - HEARTBEAT_WRAP_MARGIN and current < HEARTBEAT_WRAP_MARGIN
    return not wrapped


class AlarmManager:
    """Непринятые тревоги. Пока они есть — играет звук."""

    def __init__(self) -> None:
        self._pending: dict[str, Event] = {}

    def register(self, events: Iterable[Event]) -> list[Event]:
        """Добавить тревожные события; вернуть те, что новые (для всплывающего окна)."""
        new: list[Event] = []
        for event in events:
            if event.is_alarm and event.alarm_key not in self._pending:
                self._pending[event.alarm_key] = event
                new.append(event)
        return new

    def acknowledge(self) -> list[Event]:
        """Дежурный нажал «Принято»: звук выключается, цвета остаются по факту."""
        accepted = list(self._pending.values())
        self._pending.clear()
        return accepted

    @property
    def sound_required(self) -> bool:
        return bool(self._pending)

    @property
    def pending(self) -> list[Event]:
        return sorted(self._pending.values(), key=lambda event: event.timestamp)

    def is_pending(self, floor: int, sensor: int | None = None) -> bool:
        return any(
            event.floor == floor and (sensor is None or event.sensor == sensor) for event in self._pending.values()
        )
