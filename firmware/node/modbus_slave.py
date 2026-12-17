"""Modbus RTU slave узла этажа: разбор запроса и сборка ответа.

Модуль без железа — его же проверяют тесты на компьютере (pytest), поэтому
здесь только то, что одинаково работает в MicroPython и в обычном Python.

Карта регистров (см. CLAUDE.md):
- discrete inputs 0–3 — датчики 1–4 (1 = протечка);
- input register 0 — счётчик работы, секунды (16 бит, по кругу);
- input register 1 — версия прошивки;
- input register 2 — маска подключённых датчиков;
- coil 0 — реле клапана (на будущее).
"""

READ_COILS = 0x01
READ_DISCRETE_INPUTS = 0x02
READ_INPUT_REGISTERS = 0x04
WRITE_SINGLE_COIL = 0x05

ILLEGAL_FUNCTION = 0x01
ILLEGAL_DATA_ADDRESS = 0x02
ILLEGAL_DATA_VALUE = 0x03

EXCEPTION_FLAG = 0x80
REQUEST_SIZE = 8  # адрес, функция, 2 байта начала, 2 байта количества/значения, CRC
SENSOR_COUNT = 4
INPUT_REGISTER_COUNT = 3
COIL_COUNT = 1
COIL_ON = 0xFF00
COIL_OFF = 0x0000


def crc16(data):
    """CRC-16/MODBUS (полином 0xA001, начальное 0xFFFF)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def with_crc(body):
    crc = crc16(body)
    return bytes(body) + bytes((crc & 0xFF, crc >> 8))


def pack_bits(bits):
    """Список 0/1 → байты Modbus (младший бит первого байта — первый вход)."""
    out = bytearray((len(bits) + 7) // 8)
    for index, bit in enumerate(bits):
        if bit:
            out[index // 8] |= 1 << (index % 8)
    return bytes(out)


class NodeState:
    """Что узел отдаёт по Modbus. Прошивка обновляет поля, обработчик только читает (и пишет coil)."""

    def __init__(self, firmware_version, sensor_mask):
        self.leaks = [0] * SENSOR_COUNT
        self.uptime_s = 0
        self.firmware_version = firmware_version
        self.sensor_mask = sensor_mask
        self.coils = [0] * COIL_COUNT

    def input_registers(self):
        return [self.uptime_s & 0xFFFF, self.firmware_version & 0xFFFF, self.sensor_mask & 0xFFFF]


def _exception(address, function, code):
    return with_crc(bytes((address, function | EXCEPTION_FLAG, code)))


def _read_bits(address, function, start, count, values):
    if not 1 <= count <= len(values) or start + count > len(values):
        return _exception(address, function, ILLEGAL_DATA_ADDRESS)
    data = pack_bits(values[start : start + count])
    return with_crc(bytes((address, function, len(data))) + data)


def _read_registers(address, function, start, count, values):
    if not 1 <= count <= len(values) or start + count > len(values):
        return _exception(address, function, ILLEGAL_DATA_ADDRESS)
    data = bytearray()
    for value in values[start : start + count]:
        data.append(value >> 8)
        data.append(value & 0xFF)
    return with_crc(bytes((address, function, len(data))) + bytes(data))


def handle_request(frame, own_address, state):
    """Ответ на кадр запроса или None, если отвечать не нужно (чужой адрес, битый кадр)."""
    if len(frame) != REQUEST_SIZE or crc16(frame) != 0:
        return None  # CRC кадра вместе с CRC даёт 0, если всё цело
    address, function = frame[0], frame[1]
    if address != own_address:
        return None
    start = (frame[2] << 8) | frame[3]
    value = (frame[4] << 8) | frame[5]

    if function == READ_DISCRETE_INPUTS:
        return _read_bits(address, function, start, value, state.leaks)
    if function == READ_INPUT_REGISTERS:
        return _read_registers(address, function, start, value, state.input_registers())
    if function == READ_COILS:
        return _read_bits(address, function, start, value, state.coils)
    if function == WRITE_SINGLE_COIL:
        if start >= COIL_COUNT:
            return _exception(address, function, ILLEGAL_DATA_ADDRESS)
        if value not in (COIL_ON, COIL_OFF):
            return _exception(address, function, ILLEGAL_DATA_VALUE)
        state.coils[start] = 1 if value == COIL_ON else 0
        return bytes(frame)  # ответ на 0x05 — эхо запроса
    return _exception(address, function, ILLEGAL_FUNCTION)
