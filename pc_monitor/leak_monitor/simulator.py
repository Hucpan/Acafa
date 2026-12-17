"""Симулятор узлов этажей: отвечает по настоящему протоколу Modbus RTU.

Нужен, чтобы проверить программу без железа (`--simulate`). Через него идёт
тот же код мастера и опроса, что и с реальной шиной.
"""

from __future__ import annotations

import struct
import threading
import time
from dataclasses import dataclass, field

from .modbus_rtu import (
    FC_READ_DISCRETE_INPUTS,
    FC_READ_INPUT_REGISTERS,
    append_crc,
    check_crc,
)
from .models import SENSOR_COUNT

SIM_FIRMWARE_VERSION = 1
REQUEST_SIZE = 8
ILLEGAL_ADDRESS = 2
ILLEGAL_FUNCTION = 1
DISCRETE_INPUT_COUNT = SENSOR_COUNT
INPUT_REGISTER_COUNT = 3


@dataclass
class SimulatedNode:
    floor: int
    sensor_mask: int
    wet: set[int] = field(default_factory=set)  # номера датчиков 1..4
    online: bool = True
    boot_time: float = field(default_factory=time.monotonic)

    def discrete_inputs(self) -> list[bool]:
        return [(index + 1) in self.wet and bool(self.sensor_mask >> index & 1) for index in range(SENSOR_COUNT)]

    def input_registers(self) -> list[int]:
        heartbeat = int(time.monotonic() - self.boot_time) & 0xFFFF
        return [heartbeat, SIM_FIRMWARE_VERSION, self.sensor_mask]


class SimulatedBuilding:
    """Все виртуальные узлы. Потокобезопасно: GUI меняет, потоки шин читают."""

    def __init__(self, floors: list[int], sensor_mask: int) -> None:
        self._lock = threading.Lock()
        self._nodes = {floor: SimulatedNode(floor, sensor_mask) for floor in floors}

    def toggle_wet(self, floor: int, sensor: int) -> None:
        with self._lock:
            node = self._nodes.get(floor)
            if node is not None:
                node.wet ^= {sensor}

    def toggle_online(self, floor: int) -> None:
        with self._lock:
            node = self._nodes.get(floor)
            if node is not None:
                node.online = not node.online

    def handle(self, request: bytes, allowed_floors: frozenset[int]) -> bytes | None:
        """Ответ на запрос мастера или None (узел молчит)."""
        if len(request) != REQUEST_SIZE or not check_crc(request):
            return None
        address, function, start, count = struct.unpack(">BBHH", request[:6])
        with self._lock:
            node = self._nodes.get(address)
            if node is None or not node.online or address not in allowed_floors:
                return None
            if function == FC_READ_DISCRETE_INPUTS:
                values = node.discrete_inputs()
                if start + count > DISCRETE_INPUT_COUNT:
                    return _exception(address, function, ILLEGAL_ADDRESS)
                bits = values[start : start + count]
                data = bytes(
                    sum(1 << bit for bit in range(8) if byte * 8 + bit < count and bits[byte * 8 + bit])
                    for byte in range((count + 7) // 8)
                )
            elif function == FC_READ_INPUT_REGISTERS:
                registers = node.input_registers()
                if start + count > INPUT_REGISTER_COUNT:
                    return _exception(address, function, ILLEGAL_ADDRESS)
                data = struct.pack(f">{count}H", *registers[start : start + count])
            else:
                return _exception(address, function, ILLEGAL_FUNCTION)
        return append_crc(bytes([address, function, len(data)]) + data)


def _exception(address: int, function: int, code: int) -> bytes:
    return append_crc(bytes([address, function | 0x80, code]))


class SimulatedTransport:
    """Транспорт-заглушка одной шины: видит только узлы своей зоны."""

    def __init__(self, building: SimulatedBuilding, floors: tuple[int, ...]) -> None:
        self._building = building
        self._floors = frozenset(floors)
        self._rx = bytearray()

    def write(self, data: bytes) -> None:
        response = self._building.handle(bytes(data), self._floors)
        if response:
            self._rx += response

    def read(self, size: int, timeout_s: float) -> bytes:
        if not self._rx:
            time.sleep(timeout_s)  # как настоящий таймаут молчащего узла
            return b""
        chunk = bytes(self._rx[:size])
        del self._rx[:size]
        return chunk

    def reset_input(self) -> None:
        self._rx.clear()

    def close(self) -> None:
        self._rx.clear()
