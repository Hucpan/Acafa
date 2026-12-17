"""Тесты Modbus RTU мастера на симуляторе узлов."""

import pytest

from leak_monitor.modbus_rtu import (
    ModbusCrcError,
    ModbusExceptionResponse,
    ModbusRtuMaster,
    ModbusTimeout,
    append_crc,
    build_read_request,
    check_crc,
    crc16,
    unpack_bits,
)
from leak_monitor.simulator import SimulatedBuilding, SimulatedTransport

TIMEOUT = 0.02


def make_master(floors=(1,), mask=0b0011):
    building = SimulatedBuilding(list(floors), mask)
    transport = SimulatedTransport(building, tuple(floors))
    return building, ModbusRtuMaster(transport, TIMEOUT, inter_frame_delay_s=0)


def test_crc_known_vector():
    # классический пример из спецификации: 01 03 00 00 00 0A → CRC C5 CD
    assert append_crc(bytes.fromhex("01030000000A"))[-2:] == bytes.fromhex("C5CD")
    assert crc16(b"") == 0xFFFF


def test_request_frame_layout():
    frame = build_read_request(12, 0x02, 0, 4)
    assert frame[:6] == bytes([12, 0x02, 0, 0, 0, 4])
    assert check_crc(frame)


def test_unpack_bits_lsb_first():
    assert unpack_bits(bytes([0b0000_0101]), 4) == [True, False, True, False]


def test_read_dry_and_wet_sensors():
    building, master = make_master()
    assert master.read_discrete_inputs(1, 0, 4) == [False, False, False, False]
    building.toggle_wet(1, 2)
    assert master.read_discrete_inputs(1, 0, 4) == [False, True, False, False]


def test_disconnected_sensor_never_reports_water():
    building, master = make_master(mask=0b0001)
    building.toggle_wet(1, 2)
    assert master.read_discrete_inputs(1, 0, 4) == [False, False, False, False]


def test_read_input_registers():
    _, master = make_master(mask=0b0011)
    heartbeat, firmware, mask = master.read_input_registers(1, 0, 3)
    assert heartbeat >= 0
    assert firmware == 1
    assert mask == 0b0011


def test_offline_node_times_out():
    building, master = make_master()
    building.toggle_online(1)
    with pytest.raises(ModbusTimeout):
        master.read_discrete_inputs(1, 0, 4)


def test_unknown_address_times_out():
    _, master = make_master()
    with pytest.raises(ModbusTimeout):
        master.read_discrete_inputs(5, 0, 4)


def test_exception_response():
    _, master = make_master()
    with pytest.raises(ModbusExceptionResponse) as info:
        master.read_input_registers(1, 0, 10)
    assert info.value.code == 2


class CorruptingTransport(SimulatedTransport):
    """Портит последний байт ответа — имитация помехи."""

    def write(self, data: bytes) -> None:
        super().write(data)
        if self._rx:
            self._rx[-1] ^= 0xFF


def test_corrupted_response_raises_crc_error():
    building = SimulatedBuilding([1], 0b0011)
    master = ModbusRtuMaster(CorruptingTransport(building, (1,)), TIMEOUT, inter_frame_delay_s=0)
    with pytest.raises(ModbusCrcError):
        master.read_discrete_inputs(1, 0, 4)
