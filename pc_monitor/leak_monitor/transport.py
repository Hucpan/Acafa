"""Транспорт через COM-порт (адаптер USB–RS485 или Pico-приёмник по USB)."""

from __future__ import annotations

import serial


class SerialTransport:
    """8N1, скорость из конфига. Направление передачи переключает адаптер сам."""

    def __init__(self, port: str, baudrate: int) -> None:
        self._serial = serial.Serial(
            port=port,
            baudrate=baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0,
            write_timeout=1.0,
        )

    def write(self, data: bytes) -> None:
        self._serial.write(data)
        self._serial.flush()

    def read(self, size: int, timeout_s: float) -> bytes:
        self._serial.timeout = max(timeout_s, 0.0)
        return self._serial.read(size)

    def reset_input(self) -> None:
        self._serial.reset_input_buffer()

    def close(self) -> None:
        self._serial.close()
