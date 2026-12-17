"""Минимальный Modbus RTU master: функции 0x02 (discrete inputs) и 0x04 (input registers).

Своя реализация вместо pymodbus: нужно всего две функции, а так нет зависимости
от версий библиотеки и всё легко проверить тестами.
"""

from __future__ import annotations

import struct
import time
from typing import Protocol

from .i18n import msg

FC_READ_DISCRETE_INPUTS = 0x02
FC_READ_INPUT_REGISTERS = 0x04
EXCEPTION_FLAG = 0x80
CRC_SIZE = 2
HEADER_SIZE = 2  # адрес + код функции
EXCEPTION_BODY_SIZE = 1  # код исключения
MAX_DISCRETE_INPUTS = 2000
MAX_REGISTERS = 125

EXCEPTION_NAMES = {
    1: "פונקציה לא חוקית",
    2: "כתובת נתונים לא חוקית",
    3: "ערך לא חוקי",
    4: "תקלת התקן",
}


class ModbusError(Exception):
    """Базовая ошибка обмена."""


class ModbusTimeout(ModbusError):
    """Узел не ответил вовремя."""


class ModbusCrcError(ModbusError):
    """Ответ повреждён (помехи на линии)."""


class ModbusFrameError(ModbusError):
    """Ответ не соответствует запросу."""


class ModbusExceptionResponse(ModbusError):
    """Узел вернул код исключения Modbus."""

    def __init__(self, code: int) -> None:
        super().__init__(msg("חריגת Modbus {code}: {name}", code=code, name=msg(EXCEPTION_NAMES.get(code, "לא ידוע"))))
        self.code = code


class Transport(Protocol):
    """Байтовый канал до шины (COM-порт или симулятор)."""

    def write(self, data: bytes) -> None: ...

    def read(self, size: int, timeout_s: float) -> bytes:
        """Прочитать до size байт, ожидая не дольше timeout_s."""
        ...

    def reset_input(self) -> None: ...

    def close(self) -> None: ...


def crc16(data: bytes) -> int:
    """CRC-16/MODBUS (полином 0xA001, начальное значение 0xFFFF)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def append_crc(frame: bytes) -> bytes:
    return frame + crc16(frame).to_bytes(CRC_SIZE, "little")


def check_crc(frame: bytes) -> bool:
    if len(frame) < CRC_SIZE + 1:
        return False
    return crc16(frame[:-CRC_SIZE]) == int.from_bytes(frame[-CRC_SIZE:], "little")


def build_read_request(address: int, function: int, start: int, count: int) -> bytes:
    return append_crc(struct.pack(">BBHH", address, function, start, count))


def unpack_bits(data: bytes, count: int) -> list[bool]:
    """Биты discrete inputs: младший бит первого байта — первый вход."""
    return [bool(data[i // 8] >> (i % 8) & 1) for i in range(count)]


def unpack_registers(data: bytes) -> list[int]:
    return list(struct.unpack(f">{len(data) // 2}H", data))


class ModbusRtuMaster:
    """Мастер на одной шине. Не потокобезопасен: одна шина — один поток."""

    def __init__(self, transport: Transport, response_timeout_s: float, inter_frame_delay_s: float = 0.005):
        self._transport = transport
        self._timeout = response_timeout_s
        self._inter_frame_delay = inter_frame_delay_s

    def read_discrete_inputs(self, address: int, start: int, count: int) -> list[bool]:
        if not 1 <= count <= MAX_DISCRETE_INPUTS:
            raise ValueError(f"count вне диапазона: {count}")
        payload = self._transact(address, FC_READ_DISCRETE_INPUTS, start, count)
        expected = (count + 7) // 8
        if len(payload) != expected:
            raise ModbusFrameError(msg("צפויים {expected} בתים, התקבלו {got}", expected=expected, got=len(payload)))
        return unpack_bits(payload, count)

    def read_input_registers(self, address: int, start: int, count: int) -> list[int]:
        if not 1 <= count <= MAX_REGISTERS:
            raise ValueError(f"count вне диапазона: {count}")
        payload = self._transact(address, FC_READ_INPUT_REGISTERS, start, count)
        if len(payload) != count * 2:
            raise ModbusFrameError(msg("צפויים {expected} בתים, התקבלו {got}", expected=count * 2, got=len(payload)))
        return unpack_registers(payload)

    def _transact(self, address: int, function: int, start: int, count: int) -> bytes:
        """Отправить запрос и вернуть поле данных ответа (без счётчика байт и CRC)."""
        self._transport.reset_input()
        self._transport.write(build_read_request(address, function, start, count))
        deadline = time.monotonic() + self._timeout
        try:
            header = self._read_exact(HEADER_SIZE, deadline)
            if header[0] != address:
                raise ModbusFrameError(msg("ענתה כתובת {got} במקום {address}", got=header[0], address=address))
            if header[1] == function | EXCEPTION_FLAG:
                rest = self._read_exact(EXCEPTION_BODY_SIZE + CRC_SIZE, deadline)
                if not check_crc(header + rest):
                    raise ModbusCrcError(msg("שגיאת CRC בתשובת חריגה"))
                raise ModbusExceptionResponse(rest[0])
            if header[1] != function:
                raise ModbusFrameError(msg("קוד פונקציה {got} במקום {function}", got=header[1], function=function))
            byte_count = self._read_exact(1, deadline)
            body = self._read_exact(byte_count[0] + CRC_SIZE, deadline)
            if not check_crc(header + byte_count + body):
                raise ModbusCrcError(msg("שגיאת CRC"))
            return body[:-CRC_SIZE]
        finally:
            # пауза ≥ 3,5 символа между кадрами, чтобы следующий узел не принял мусор
            time.sleep(self._inter_frame_delay)

    def _read_exact(self, size: int, deadline: float) -> bytes:
        buffer = bytearray()
        while len(buffer) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            buffer += self._transport.read(size - len(buffer), remaining)
        if len(buffer) < size:
            raise ModbusTimeout(msg("אין תשובה" if not buffer else "התשובה נקטעה"))
        return bytes(buffer)
