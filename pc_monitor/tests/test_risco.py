"""Панель RISCO: кадры как у pyrisco, только чтение, имитация панели по TCP."""

from __future__ import annotations

import queue
import socket
import threading
from pathlib import Path

import pytest

from leak_monitor import risco
from leak_monitor.config import ConfigError, PollingConfig, load_config
from leak_monitor.models import BusStatus, NodeFailure, NodeReading
from leak_monitor.risco import (
    ReadOnlyViolation,
    RiscoAuthError,
    RiscoClient,
    RiscoPoller,
    decode_frame,
    encode_frame,
    ensure_read_only,
    pseudo_buffer,
)

PANEL_ID = 0x1234
CODE = "5678"


# ---------- совместимость с pyrisco (эталонные кадры получены из pyrisco 0.9.0) ----------
def test_frames_match_pyrisco() -> None:
    key = pseudo_buffer(PANEL_ID)
    assert encode_frame(7, "ZSTT*12?", None).hex() == "0230375a5354542a31323f173531373003"
    assert encode_frame(7, "ZSTT*12?", key).hex() == "021158e7fb1010d35a370b46d7c69774bd2503"
    assert encode_frame(3, "RMT=5678", key).hex() == "021158e3f30ed333280c43d0c69504bf2c03"


def test_decode_reverses_encode_with_escaped_bytes() -> None:
    key = pseudo_buffer(PANEL_ID)
    for cmd_id in range(1, 50):
        frame = decode_frame(encode_frame(cmd_id, "ZLBL*3=קומה 5", key), key)
        assert (frame.cmd_id, frame.text, frame.encrypted) == (cmd_id, "ZLBL*3=קומה 5", True)


@pytest.mark.parametrize(
    "command",
    ["ZBYPAS=12", "ZBYPAS12", "ARM=1", "DISARM=1", "CLOCK=20261218", "ZLBL*3=x", "PRG", "ZSTT*12", "RMT=12ab", ""],
)
def test_write_commands_are_refused(command: str) -> None:
    with pytest.raises(ReadOnlyViolation):
        ensure_read_only(command)


@pytest.mark.parametrize("command", ["RID", "LCL", "RMT=1234", "DCN", "CLOCK", "ZSTT*512?", "ZLBL*7?", "ACK"])
def test_read_commands_are_allowed(command: str) -> None:
    ensure_read_only(command)


# ---------- имитация панели ----------
class FakePanel(threading.Thread):
    """Принимает соединения и отвечает как панель: шифрует после RID, проверяет код, отдаёт зоны."""

    def __init__(self, zones: dict[int, str], code: str = CODE) -> None:
        super().__init__(daemon=True)
        self.zones = dict(zones)
        self.code = code
        self.received: list[str] = []
        self.logins = 0
        self.push_next: tuple[int, str] | None = None
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.stopped = False

    def run(self) -> None:
        while not self.stopped:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                self._serve(conn)

    def _serve(self, conn: socket.socket) -> None:
        key = pseudo_buffer(PANEL_ID)
        encrypted = False
        buffer = bytearray()
        conn.settimeout(5)
        while True:
            try:
                chunk = conn.recv(4096)
            except OSError:
                return
            if not chunk:
                return
            buffer += chunk
            while risco.ETX in buffer:
                end = _frame_end(buffer)
                if end is None:
                    break
                frame = decode_frame(bytes(buffer[: end + 1]), key)
                del buffer[: end + 1]
                self.received.append(frame.text)
                reply = self._answer(frame.text)
                if reply is None:
                    continue
                if frame.text == "RID":
                    conn.sendall(encode_frame(frame.cmd_id or 0, reply, None))
                    encrypted = True
                    continue
                if self.push_next is not None and frame.text.startswith("ZSTT"):
                    zone, status = self.push_next
                    self.push_next = None
                    conn.sendall(encode_frame(60, f"ZSTT{zone}={status}", key if encrypted else None))
                conn.sendall(encode_frame(frame.cmd_id or 0, reply, key if encrypted else None))
                if frame.text == "DCN":
                    return

    def _answer(self, text: str) -> str | None:
        if text == "ACK":
            return None
        if text == "RID":
            return f"RID={PANEL_ID:X}"
        if text in ("LCL", "DCN"):
            return "ACK"
        if text.startswith("RMT="):
            self.logins += 1
            return "ACK" if text == f"RMT={self.code}" else "N06"
        if text == "CLOCK":
            return "CLOCK=18/12/2026 12:00"
        if text.startswith("ZSTT*"):
            zone = int(text[5:-1])
            return f"ZSTT*{zone}={self.zones[zone]}" if zone in self.zones else "N19"
        if text.startswith("ZTYPE*"):
            zone = int(text[6:-1])
            return f"ZTYPE*{zone}={'1' if zone in self.zones else '0'}"
        if text.startswith("ZLBL*"):
            zone = int(text[5:-1])
            return f"ZLBL*{zone}=קומה {zone}"
        return "N05"

    def close(self) -> None:
        self.stopped = True
        self.server.close()


def _frame_end(buffer: bytearray) -> int | None:
    index = 1
    while index < len(buffer):
        if buffer[index] == risco.DLE:
            index += 2
            continue
        if buffer[index] == risco.ETX:
            return index
        index += 1
    return None


@pytest.fixture
def panel():
    fake = FakePanel({1: "A----------", 2: "AO---------", 3: "AOY--------", 5: "----------N"})
    fake.start()
    yield fake
    fake.close()


def test_client_reads_zones(panel: FakePanel) -> None:
    client = RiscoClient("127.0.0.1", panel.port, CODE, timeout_s=2)
    client.connect()
    assert client.zone_status(1).open is False
    assert client.zone_status(2).open is True
    assert client.zone_status(3).bypassed and client.zone_status(3).open
    assert client.zone_status(5).present is False
    assert client.zone_status(9).present is False  # панель отказала — «нет датчика», связь цела
    assert client.zone_label(2) == "קומה 2"
    client.keep_alive()
    client.close()
    assert panel.received[:3] == ["RID", "LCL", f"RMT={CODE}"]
    assert panel.received[-1] == "DCN"
    for command in panel.received:
        ensure_read_only(command)


def test_wrong_code_is_auth_error(panel: FakePanel) -> None:
    client = RiscoClient("127.0.0.1", panel.port, "1111", timeout_s=2)
    with pytest.raises(RiscoAuthError):
        client.connect()


def test_push_from_panel_is_acknowledged(panel: FakePanel) -> None:
    client = RiscoClient("127.0.0.1", panel.port, CODE, timeout_s=2)
    client.connect()
    panel.push_next = (1, "AO---------")
    client.zone_status(2)
    assert client.pushed[1].open
    client.close()
    assert "ACK" in panel.received


# ---------- поток опроса ----------
CONFIG = """
[[buses]]
id = 1
name = "RISCO 1"
zone = "1-3"

[buses.risco]
host = "127.0.0.1"
port = {port}
floors = {{ 1 = [1, 2, 0, 0], 2 = [3, 5, 9, 0] }}
"""


def load(tmp_path: Path, text: str):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return load_config(path)


def test_config_reads_risco_table(tmp_path: Path) -> None:
    config = load(tmp_path, CONFIG.format(port=1000))
    bus = config.buses[0]
    assert bus.risco is not None
    assert bus.installed == (1, 2)
    assert bus.port == "127.0.0.1"
    assert bus.risco.zones_of(2) == (3, 5, 9, 0)


@pytest.mark.parametrize(
    "floors",
    ["{ 1 = [1, 1] }", "{ 1 = [1, 2, 3, 4, 5] }", "{ 1 = [600] }", "{}", "{ 9 = [1] }"],
)
def test_config_rejects_bad_risco_table(tmp_path: Path, floors: str) -> None:
    text = CONFIG.format(port=1000).replace("{ 1 = [1, 2, 0, 0], 2 = [3, 5, 9, 0] }", floors)
    with pytest.raises(ConfigError):
        load(tmp_path, text)


def drain(out: queue.Queue) -> list:
    items = []
    while not out.empty():
        items.append(out.get_nowait())
    return items


def test_poller_turns_zones_into_floors(tmp_path: Path, panel: FakePanel) -> None:
    config = load(tmp_path, CONFIG.format(port=panel.port))
    out: queue.Queue = queue.Queue()
    poller = RiscoPoller(config.buses[0], PollingConfig(), lambda: CODE, out)
    assert poller.poll_cycle() == PollingConfig().poll_interval_s
    items = drain(out)
    readings = {item.floor: item for item in items if isinstance(item, NodeReading)}
    assert readings[1].leaks == (False, True, False, False)
    assert readings[1].sensor_mask == 0b0011
    assert readings[2].leaks == (True, False, False, False)  # зона 3 мокрая, хотя в обходе
    assert readings[2].sensor_mask == 0b0001  # зона 5 «N», зоны 9 нет
    assert any(isinstance(item, BusStatus) and item.port_ok for item in items)

    panel.zones[2] = "A----------"  # высохло
    poller.poll_cycle()
    readings = {item.floor: item for item in drain(out) if isinstance(item, NodeReading)}
    assert readings[1].leaks == (False, False, False, False)
    poller.stop()
    poller._drop()
    for command in panel.received:
        ensure_read_only(command)


def test_poller_stops_after_wrong_code(tmp_path: Path, panel: FakePanel) -> None:
    config = load(tmp_path, CONFIG.format(port=panel.port))
    out: queue.Queue = queue.Queue()
    poller = RiscoPoller(config.buses[0], PollingConfig(), lambda: "1111", out)
    assert poller.poll_cycle() is None  # не повторять — иначе панель может заблокировать доступ
    assert panel.logins == 1
    items = drain(out)
    assert any(isinstance(item, BusStatus) and not item.port_ok for item in items)
    assert {item.floor for item in items if isinstance(item, NodeFailure)} == {1, 2}


def test_poller_without_code_does_not_connect(tmp_path: Path, panel: FakePanel) -> None:
    config = load(tmp_path, CONFIG.format(port=panel.port))
    poller = RiscoPoller(config.buses[0], PollingConfig(), lambda: "", queue.Queue())
    assert poller.poll_cycle() is None
    assert panel.received == []


def test_poller_reports_lost_panel(tmp_path: Path) -> None:
    free = socket.create_server(("127.0.0.1", 0))
    port = free.getsockname()[1]
    free.close()  # на этом порту никто не слушает
    config = load(tmp_path, CONFIG.format(port=port))
    out: queue.Queue = queue.Queue()
    poller = RiscoPoller(config.buses[0], PollingConfig(), lambda: CODE, out)
    assert poller.poll_cycle() == 5.0
    assert poller.poll_cycle() == 10.0  # пауза растёт
    items = drain(out)
    assert sum(isinstance(item, BusStatus) for item in items) == 1
    assert sum(isinstance(item, NodeFailure) for item in items) == 4
