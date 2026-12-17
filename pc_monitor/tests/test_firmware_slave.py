"""Совместимость прошивки узла (firmware/node/modbus_slave.py) с мастером программы."""

import importlib.util
from pathlib import Path

import pytest

from leak_monitor.modbus_rtu import ModbusExceptionResponse, ModbusRtuMaster, ModbusTimeout, append_crc, crc16
from leak_monitor.poller import read_node

SLAVE_PATH = Path(__file__).resolve().parents[2] / "firmware" / "node" / "modbus_slave.py"
spec = importlib.util.spec_from_file_location("modbus_slave", SLAVE_PATH)
slave = importlib.util.module_from_spec(spec)
spec.loader.exec_module(slave)

ADDRESS = 7
TIMEOUT = 0.02


class FirmwareTransport:
    """Линия RS-485 с одним узлом, на котором крутится обработчик из прошивки."""

    def __init__(self, state: "slave.NodeState") -> None:
        self.state = state
        self.pending = b""

    def write(self, data: bytes) -> None:
        self.pending += slave.handle_request(data, ADDRESS, self.state) or b""

    def read(self, size: int, timeout_s: float) -> bytes:
        chunk, self.pending = self.pending[:size], self.pending[size:]
        return chunk

    def reset_input(self) -> None:
        self.pending = b""

    def close(self) -> None:
        pass


@pytest.fixture
def node():
    state = slave.NodeState(firmware_version=1, sensor_mask=0b0011)
    return state, ModbusRtuMaster(FirmwareTransport(state), TIMEOUT, inter_frame_delay_s=0)


def test_crc_matches_master():
    data = bytes.fromhex("01030000000A")
    assert slave.crc16(data) == crc16(data)
    assert slave.with_crc(data) == append_crc(data)


def test_read_node_through_firmware(node):
    state, master = node
    state.leaks = [0, 1, 0, 0]
    state.uptime_s = 70000  # больше 16 бит — уходит по кругу
    reading = read_node(master, bus_id=1, floor=ADDRESS)
    assert reading.leaks == (False, True, False, False)
    assert reading.heartbeat == 70000 & 0xFFFF
    assert reading.firmware == 1
    assert reading.sensor_mask == 0b0011


def test_other_address_is_silent(node):
    _, master = node
    with pytest.raises(ModbusTimeout):
        master.read_discrete_inputs(ADDRESS + 1, 0, 4)


def test_out_of_range_gives_exception(node):
    _, master = node
    with pytest.raises(ModbusExceptionResponse):
        master.read_input_registers(ADDRESS, 2, 5)


def test_broken_crc_is_ignored(node):
    state, _ = node
    frame = bytearray(append_crc(bytes([ADDRESS, 0x02, 0, 0, 0, 4])))
    frame[-1] ^= 0xFF
    assert slave.handle_request(bytes(frame), ADDRESS, state) is None


def test_write_coil_echo(node):
    state, _ = node
    frame = append_crc(bytes([ADDRESS, 0x05, 0, 0, 0xFF, 0x00]))
    assert slave.handle_request(frame, ADDRESS, state) == frame
    assert state.coils == [1]
