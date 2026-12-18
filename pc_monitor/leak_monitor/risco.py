"""Чтение зон охранной панели RISCO (LightSYS Plus, ProSYS) по локальной сети — ТОЛЬКО ЧТЕНИЕ.

Зачем: в здании датчики протечки уже подключены к зонам панелей RISCO. Программа читает
состояние зон так же, как это делает их программа (digivod), и показывает этаж красным,
пока зона открыта (мокро), сколько бы раз ни нажимали «השתק צופר».

Протокол (TCP, обычно порт 1000) повторяет открытую библиотеку pyrisco
(https://github.com/OnFreund/pyrisco, MIT License, Copyright (c) 2020 On Freund):
кадр STX [0x11 если зашифрован] <id 2 цифры><команда> ETB <CRC 4 hex> ETX, байты DLE/STX/ETX
экранируются DLE, шифрование — XOR с псевдослучайной последовательностью от номера панели (RID).

Безопасность — главное требование:
- отправляются только команды из READ_ONLY_COMMANDS (вход, выход, проверка связи, чтение зон);
  всё остальное (постановка/снятие, обход зоны, запись настроек, часы) запрещено в коде — ensure_read_only;
- неверный код (ответ N06) не повторяется: после него опрос останавливается, чтобы панель не заблокировала
  доступ и не писала в журнал попытки подбора кода.
"""

from __future__ import annotations

import contextlib
import logging
import queue
import re
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from .config import RISCO_DEFAULT_PORT, BusConfig, PollingConfig  # noqa: F401 (RISCO_DEFAULT_PORT — для risco_tool)
from .i18n import Msg, msg
from .models import SENSOR_COUNT, BusStatus, NodeFailure, NodeReading, now_local

logger = logging.getLogger(__name__)

STX, ETX, DLE, ETB = 0x02, 0x03, 0x10, 0x17
ENCRYPTED_FLAG = 0x11
MAX_CMD_ID = 49  # id 1–49 — наши запросы; больше — сообщения, которые панель шлёт сама
CONNECT_TIMEOUT_S = 10.0
COMMAND_TIMEOUT_S = 5.0
KEEP_ALIVE_S = 5.0
WRONG_CODE = "N06"

# Команды, которые программе разрешено отправлять. Сравнение точное или по регулярному выражению:
# ни одна из них ничего не меняет в панели.
READ_ONLY_COMMANDS = (
    re.compile(r"RID"),  # номер панели (ключ шифрования)
    re.compile(r"LCL"),  # локальный сеанс
    re.compile(r"RMT=\d{4,6}"),  # вход по коду
    re.compile(r"DCN"),  # выход
    re.compile(r"CLOCK"),  # проверка связи: чтение часов (без «=» — запись запрещена)
    re.compile(r"PNLCNF"),  # тип панели
    re.compile(r"FSVER\?"),  # версия прошивки
    re.compile(r"ZTYPE\*\d{1,3}\?"),  # тип зоны
    re.compile(r"ZSTT\*\d{1,3}\?"),  # состояние зоны
    re.compile(r"ZLBL\*\d{1,3}\?"),  # название зоны
    re.compile(r"ACK"),  # подтверждение сообщения панели
)


class RiscoError(Exception):
    """Нет связи с панелью или она ответила не так."""


class RiscoRefused(RiscoError):
    """Панель ответила кодом ошибки (N…/B…) на наш запрос — связь при этом в порядке."""


class RiscoAuthError(RiscoError):
    """Панель не приняла код доступа. Повторять нельзя."""


class ReadOnlyViolation(RuntimeError):
    """Попытка отправить команду, которая может что-то изменить в панели."""


def ensure_read_only(command: str) -> None:
    if not any(pattern.fullmatch(command) for pattern in READ_ONLY_COMMANDS):
        raise ReadOnlyViolation(f"Команда запрещена (только чтение): {command[:12]!r}")


def crc16(data: bytes) -> str:
    """CRC-16 (полином 0xA001, начальное 0xFFFF) — как в pyrisco, 4 hex-цифры."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return f"{crc:04X}"


def pseudo_buffer(panel_id: int) -> bytes:
    """Последовательность для XOR-шифрования (pyrisco RiscoCrypt._create_pseudo_buffer)."""
    if panel_id == 0:
        return bytes(255)
    out = bytearray(255)
    pid = panel_id
    for index in range(255):
        bit = 0
        for mask in (2, 4, 16, 32768):
            if pid & mask:
                bit ^= 1
        pid = pid << 1 | bit
        out[index] = pid & 0xFF
    return bytes(out)


def _escape(data: bytes) -> bytes:
    out = bytearray()
    for byte in data:
        if byte in (DLE, STX, ETX):
            out.append(DLE)
        out.append(byte)
    return bytes(out)


def _unescape(data: bytes) -> bytes:
    out = bytearray()
    escaped = False
    for byte in data:
        if byte == DLE and not escaped:
            escaped = True
            continue
        out.append(byte)
        escaped = False
    return bytes(out)


def _xor(data: bytes, key: bytes) -> bytes:
    return bytes(byte ^ key[index % len(key)] for index, byte in enumerate(data))


def encode_frame(cmd_id: int, command: str, key: bytes | None) -> bytes:
    """Кадр команды; key=None — без шифрования."""
    body = f"{cmd_id:02d}{command}".encode() + bytes([ETB])
    body += crc16(body).encode("ascii")
    if key is not None:
        return bytes([STX, ENCRYPTED_FLAG]) + _escape(_xor(body, key)) + bytes([ETX])
    return bytes([STX]) + _escape(body) + bytes([ETX])


@dataclass(frozen=True)
class Frame:
    cmd_id: int | None  # None — сообщение об ошибке без номера
    text: str
    encrypted: bool


def decode_frame(raw: bytes, key: bytes | None) -> Frame:
    """raw — кадр от STX до ETX включительно. Бросает RiscoError, если кадр испорчен."""
    if len(raw) < 3 or raw[0] != STX or raw[-1] != ETX:
        raise RiscoError("испорченный кадр")
    encrypted = raw[1] == ENCRYPTED_FLAG
    data = _unescape(raw[2:-1] if encrypted else raw[1:-1])
    if encrypted:
        if key is None:
            raise RiscoError("зашифрованный кадр до получения номера панели")
        data = _xor(data, key)
    body, separator, crc = data.partition(bytes([ETB]))
    if not separator or crc16(body + bytes([ETB])).encode("ascii") != crc:
        raise RiscoError("неверная контрольная сумма")
    text = body.decode("utf-8", errors="replace")
    if text[:1] in ("N", "B"):
        return Frame(None, text, encrypted)
    if len(text) < 2 or not text[:2].isdigit():
        raise RiscoError("кадр без номера")
    return Frame(int(text[:2]), text[2:], encrypted)


@dataclass(frozen=True)
class ZoneState:
    """Состояние зоны по строке ZSTT. Буквы — из pyrisco; T/R/L (вскрытие, неисправность, потеря)
    по документации не подтверждены, поэтому только пишутся в журнал."""

    raw: str

    @property
    def present(self) -> bool:
        return bool(self.raw) and not self.raw.endswith("N")

    @property
    def open(self) -> bool:
        return "O" in self.raw  # контакт разомкнут/замкнут — для щупа это «мокро»

    @property
    def bypassed(self) -> bool:
        return "Y" in self.raw

    @property
    def trouble(self) -> str:
        return "".join(flag for flag in "TRL" if flag in self.raw)


class RiscoClient:
    """Один сеанс с панелью: синхронно, по одной команде, с подтверждением сообщений панели."""

    def __init__(self, host: str, port: int, code: str, timeout_s: float = COMMAND_TIMEOUT_S) -> None:
        self.host, self.port = host, port
        self._code = code
        self._timeout = timeout_s
        self._sock: socket.socket | None = None
        self._key: bytes | None = None
        self._encrypt = False
        self._buffer = bytearray()
        self._cmd_id = 0
        self.pushed: dict[int, ZoneState] = {}  # зоны, о которых панель сообщила сама

    # ---------- сеанс ----------
    def connect(self, connect_timeout_s: float = CONNECT_TIMEOUT_S) -> None:
        if not re.fullmatch(r"\d{4,6}", self._code or ""):
            raise RiscoAuthError("код доступа должен быть 4–6 цифр")
        self._sock = socket.create_connection((self.host, self.port), timeout=connect_timeout_s)
        self._sock.settimeout(self._timeout)
        try:
            self._key = pseudo_buffer(int(self.query("RID"), 16))
            if self.command("LCL") != "ACK":
                raise RiscoError("панель не подтвердила LCL")
            reply = self.command(f"RMT={self._code}")
            if reply.endswith(WRONG_CODE):
                raise RiscoAuthError("панель не приняла код доступа")
            if reply != "ACK":
                raise RiscoError(f"панель не подтвердила вход: {reply}")
        except BaseException:
            self.abort()
            raise

    def close(self) -> None:
        """Вежливый выход (DCN), потом закрыть сокет."""
        if self._sock is None:
            return
        with contextlib.suppress(OSError, RiscoError):
            self.command("DCN")
        self.abort()

    def abort(self) -> None:
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()
        self._sock = None

    @property
    def connected(self) -> bool:
        return self._sock is not None

    # ---------- команды ----------
    def command(self, command: str) -> str:
        """Отправить разрешённую команду и вернуть ответ панели (без номера)."""
        ensure_read_only(command)
        if self._sock is None:
            raise RiscoError("нет соединения")
        self._cmd_id = self._cmd_id % MAX_CMD_ID + 1
        cmd_id = self._cmd_id
        self._send(cmd_id, command)
        deadline = time.monotonic() + self._timeout
        while True:
            frame = self._read_frame(deadline)
            if frame.cmd_id is None:
                return frame.text  # «N06» и подобные: ошибка на наш запрос
            if frame.cmd_id > MAX_CMD_ID:
                self._handle_push(frame)
                continue
            if frame.cmd_id == cmd_id:
                return frame.text
            logger.debug("RISCO %s: чужой ответ id=%s %r", self.host, frame.cmd_id, frame.text[:20])

    def query(self, command: str) -> str:
        """Команда-вопрос: ответ «КОМАНДА=значение» → значение."""
        reply = self.command(command)
        if reply[:1] in ("N", "B"):
            raise RiscoRefused(f"панель отказала на {command}: {reply[:8]}")
        _, separator, value = reply.partition("=")
        if not separator:
            raise RiscoError(f"неожиданный ответ на {command}: {reply[:20]}")
        return value

    def zone_status(self, zone: int) -> ZoneState:
        """Состояние зоны; зона, о которой панель отказалась отвечать, — «нет датчика»."""
        try:
            return ZoneState(self.query(f"ZSTT*{zone}?").strip())
        except RiscoRefused:
            return ZoneState("")

    def zone_used(self, zone: int) -> bool:
        try:
            value = self.query(f"ZTYPE*{zone}?").strip()
        except RiscoRefused:
            return False
        return value[:1].isdigit() and value[:1] != "0"  # как в pyrisco: 0 — зона не используется

    def zone_label(self, zone: int) -> str:
        try:
            return self.query(f"ZLBL*{zone}?").strip()
        except RiscoRefused:
            return ""

    def keep_alive(self) -> None:
        self.query("CLOCK")

    # ---------- кадры ----------
    def _send(self, cmd_id: int, command: str) -> None:
        assert self._sock is not None
        key = self._key if self._encrypt else None
        self._sock.sendall(encode_frame(cmd_id, command, key))

    def _handle_push(self, frame: Frame) -> None:
        self._send(frame.cmd_id or 0, "ACK")
        match = re.fullmatch(r"ZSTT(\d+)=(.*)", frame.text)
        if match:
            self.pushed[int(match.group(1))] = ZoneState(match.group(2).strip())

    def _read_frame(self, deadline: float) -> Frame:
        assert self._sock is not None
        while True:
            frame = self._take_frame()
            if frame is not None:
                return frame
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RiscoError("панель не ответила")
            self._sock.settimeout(remaining)
            chunk = self._sock.recv(4096)
            if not chunk:
                raise RiscoError("панель закрыла соединение")
            self._buffer += chunk

    def _take_frame(self) -> Frame | None:
        start = self._buffer.find(bytes([STX]))
        if start < 0:
            self._buffer.clear()
            return None
        index = start + 1
        while index < len(self._buffer):
            byte = self._buffer[index]
            if byte == DLE:
                index += 2
                continue
            if byte == ETX:
                raw = bytes(self._buffer[start : index + 1])
                del self._buffer[: index + 1]
                frame = decode_frame(raw, self._key)
                if frame.encrypted:
                    self._encrypt = True  # панель шифрует — шифруем и мы до конца сеанса
                return frame
            index += 1
        return None


# ---------------------------------------------------------------------------
# Поток опроса: панель RISCO вместо шины RS-485
# ---------------------------------------------------------------------------

ClientFactory = Callable[[str, int, str], RiscoClient]


class RiscoPoller(threading.Thread):
    """Читает зоны одной панели и выдаёт такие же сообщения, как BusPoller: этаж = 4 датчика-зоны."""

    def __init__(
        self,
        bus: BusConfig,
        polling: PollingConfig,
        code_loader: Callable[[], str],
        out: queue.Queue,
        client_factory: ClientFactory = RiscoClient,
    ) -> None:
        super().__init__(name=f"risco-{bus.id}", daemon=True)
        assert bus.risco is not None
        self._bus = bus
        self._risco = bus.risco
        self._polling = polling
        self._code_loader = code_loader
        self._out = out
        self._factory = client_factory
        self._stop_event = threading.Event()
        self._client: RiscoClient | None = None
        self._ok: bool | None = None
        self._retry_delay_s = 5.0
        self._sweeps = 0
        self._trouble: dict[int, str] = {}
        self._last_keep_alive = 0.0

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        logger.info("RISCO %s (%s): старт, этажи %s", self._bus.id, self._risco.host, self._bus.installed)
        while not self._stop_event.is_set():
            try:
                pause = self.poll_cycle()
            except Exception:  # поток не должен умирать
                logger.exception("RISCO %s: непредвиденная ошибка", self._bus.id)
                self._drop()
                pause = self._next_retry_delay()
            if pause is None:
                break
            self._stop_event.wait(pause)
        if self._client is not None:
            self._client.close()
            self._client = None

    def poll_cycle(self) -> float | None:
        """Один круг. None — остановиться совсем (неверный код или его нет)."""
        if self._client is None:
            code = self._code_loader()
            if not code:
                self._set_status(False, msg("לא הוזן קוד גישה לבקר {host}", host=self._risco.host))
                self._report_all_failed(msg("אין קוד גישה לבקר RISCO"))
                return None
            client = self._factory(self._risco.host, self._risco.port, code)
            try:
                client.connect()
            except RiscoAuthError as error:
                # Не повторяем: панель может заблокировать доступ после нескольких неверных кодов.
                logger.error("RISCO %s: %s — опрос остановлен", self._bus.id, error)
                self._set_status(False, msg("הבקר {host} לא קיבל את קוד הגישה — הקריאה הופסקה", host=self._risco.host))
                self._report_all_failed(msg("קוד הגישה לבקר RISCO לא התקבל"))
                return None
            except (OSError, RiscoError) as error:
                text = msg("אין חיבור לבקר {host} ({error})", host=self._risco.host, error=str(error))
                self._set_status(False, text)
                self._report_all_failed(msg("אין חיבור לבקר RISCO"))
                return self._next_retry_delay()
            self._client = client
            self._last_keep_alive = time.monotonic()

        try:
            readings = self._sweep(self._client)
            if time.monotonic() - self._last_keep_alive >= KEEP_ALIVE_S:
                self._client.keep_alive()
                self._last_keep_alive = time.monotonic()
        except (OSError, RiscoError) as error:
            logger.warning("RISCO %s: связь потеряна: %s", self._bus.id, error)
            self._drop()
            self._set_status(False, msg("החיבור לבקר {host} אבד ({error})", host=self._risco.host, error=str(error)))
            self._report_all_failed(msg("החיבור לבקר RISCO אבד"))
            return self._next_retry_delay()

        for reading in readings:
            self._out.put(reading)
        self._set_status(True, msg("מחובר לבקר {host} (קריאה בלבד)", host=self._risco.host))
        self._retry_delay_s = 5.0
        return self._polling.poll_interval_s

    def _sweep(self, client: RiscoClient) -> list[NodeReading]:
        """Прочитать все зоны всех этажей; сообщения панели, пришедшие по пути, тоже учитываются."""
        statuses: dict[int, ZoneState] = {}
        for _, zones in self._risco.floors:
            for zone in zones:
                if self._stop_event.is_set():
                    return []
                if zone:
                    statuses[zone] = client.zone_status(zone)
        statuses.update({zone: state for zone, state in client.pushed.items() if zone in statuses})
        client.pushed.clear()

        self._sweeps = (self._sweeps + 1) % 65536
        timestamp = now_local()
        readings = []
        for floor, zones in self._risco.floors:
            if floor not in self._bus.installed:
                continue
            leaks: list[bool] = []
            mask = 0
            for index in range(SENSOR_COUNT):
                zone = zones[index] if index < len(zones) else 0
                state = statuses.get(zone) if zone else None
                present = state is not None and state.present
                if present:
                    mask |= 1 << index
                    self._log_flags(floor, index + 1, zone, state)
                leaks.append(bool(present and state.open))
            readings.append(NodeReading(self._bus.id, floor, tuple(leaks), self._sweeps, 0, mask, timestamp))
        return readings

    def _log_flags(self, floor: int, sensor: int, zone: int, state: ZoneState) -> None:
        flags = state.trouble + ("Y" if state.bypassed else "")
        if self._trouble.get(zone, "") != flags:
            self._trouble[zone] = flags
            if flags:
                logger.warning(
                    "RISCO этаж %s датчик %s (зона %s): флаги %r [%s]", floor, sensor, zone, flags, state.raw
                )

    def _drop(self) -> None:
        if self._client is not None:
            self._client.abort()
        self._client = None

    def _next_retry_delay(self) -> float:
        delay = self._retry_delay_s
        self._retry_delay_s = min(self._retry_delay_s * 2, 300.0)
        return delay

    def _report_all_failed(self, reason: Msg) -> None:
        timestamp = now_local()
        for floor in self._bus.installed:
            self._out.put(NodeFailure(self._bus.id, floor, reason, timestamp))

    def _set_status(self, ok: bool, message: Msg) -> None:
        if ok == self._ok:
            return
        self._ok = ok
        (logger.info if ok else logger.error)("RISCO %s: %s", self._bus.id, message)
        self._out.put(BusStatus(self._bus.id, ok, message, now_local()))
