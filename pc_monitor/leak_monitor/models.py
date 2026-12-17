"""Сообщения, которые потоки опроса шин передают в GUI через очередь."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .i18n import Msg

SENSOR_COUNT = 4  # датчиков на узле этажа (discrete inputs 0–3)


def now_local() -> datetime:
    """Текущее время с часовым поясом (в журнале видно смещение от UTC)."""
    return datetime.now().astimezone()


@dataclass(frozen=True)
class NodeReading:
    """Успешный ответ узла этажа."""

    bus_id: int
    floor: int
    leaks: tuple[bool, ...]  # True = вода на датчике (discrete input = 1)
    heartbeat: int  # input register 0
    firmware: int  # input register 1
    sensor_mask: int  # input register 2: бит i = датчик i+1 подключён
    timestamp: datetime


@dataclass(frozen=True)
class NodeFailure:
    """Узел не ответил или ответил с ошибкой."""

    bus_id: int
    floor: int
    reason: str | Msg
    timestamp: datetime


@dataclass(frozen=True)
class BusStatus:
    """Состояние COM-порта шины (адаптер подключён / потерян)."""

    bus_id: int
    port_ok: bool
    message: str | Msg
    timestamp: datetime
