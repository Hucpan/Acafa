"""Тесты конфига и одного круга опроса шины через симулятор."""

import queue
from pathlib import Path

import pytest

from leak_monitor.config import BusConfig, ConfigError, PollingConfig, load_config, parse_floors
from leak_monitor.models import BusStatus, NodeFailure, NodeReading
from leak_monitor.poller import BusPoller
from leak_monitor.simulator import SimulatedBuilding, SimulatedTransport

PROJECT = Path(__file__).resolve().parent.parent


def test_parse_floors_ranges():
    assert parse_floors(["1-3", 5]) == (1, 2, 3, 5)


@pytest.mark.parametrize("bad", [["5-1"], [0], [1, 1], ["300"]])
def test_parse_floors_rejects_bad(bad):
    with pytest.raises(ConfigError):
        parse_floors(bad)


@pytest.mark.parametrize("name", ["config.toml", "config.building.toml"])
def test_shipped_configs_load(name):
    config = load_config(PROJECT / name)
    zones = [floor for bus in config.buses for floor in bus.zone]
    assert sorted(zones) == list(range(1, 71))
    assert config.plan.image.exists()
    assert len(config.plan.sensors) == 4


def test_building_config_polls_all_floors():
    config = load_config(PROJECT / "config.building.toml")
    assert sum(len(bus.installed) for bus in config.buses) == 70


def make_poller(floors, online=True, factory=None):
    building = SimulatedBuilding(list(floors), 0b0011)
    if not online:
        building.toggle_online(floors[0])
    bus = BusConfig(1, "Шина 1", "SIM", tuple(floors), tuple(floors))
    polling = PollingConfig(response_timeout_s=0.02, poll_interval_s=0)
    out = queue.Queue()
    poller = BusPoller(bus, polling, factory or (lambda: SimulatedTransport(building, bus.installed)), out)
    return building, poller, out


def drain(out):
    items = []
    while not out.empty():
        items.append(out.get())
    return items


def test_poll_cycle_reads_every_floor():
    building, poller, out = make_poller((1, 2))
    building.toggle_wet(2, 1)
    poller.poll_cycle()
    items = drain(out)
    assert [item.port_ok for item in items if isinstance(item, BusStatus)] == [True]
    readings = {item.floor: item for item in items if isinstance(item, NodeReading)}
    assert readings[1].leaks[0] is False
    assert readings[2].leaks[0] is True


def test_poll_cycle_reports_silent_node():
    _, poller, out = make_poller((1,), online=False)
    poller.poll_cycle()
    assert any(isinstance(item, NodeFailure) for item in drain(out))


def test_missing_port_reports_failures_for_all_floors():
    def broken_factory():
        raise OSError("порт не найден")

    _, poller, out = make_poller((1, 2), factory=broken_factory)
    poller.poll_cycle()
    items = drain(out)
    assert isinstance(items[0], BusStatus) and not items[0].port_ok
    assert sorted(item.floor for item in items if isinstance(item, NodeFailure)) == [1, 2]


class FlakyTransport:
    """Порт открывается, но запись сразу падает — как чужое устройство на COM-порте."""

    def write(self, data: bytes) -> None:
        raise OSError("Write timeout")

    def read(self, size: int, timeout_s: float) -> bytes:
        return b""

    def reset_input(self) -> None:
        pass

    def close(self) -> None:
        pass


def test_port_that_breaks_right_after_opening_backs_off_quietly():
    _, poller, out = make_poller((1, 2), factory=FlakyTransport)
    delays = [poller.poll_cycle() for _ in range(5)]
    statuses = [item for item in drain(out) if isinstance(item, BusStatus)]
    assert delays == [1.0, 2.0, 4.0, 8.0, 10.0]
    assert [status.port_ok for status in statuses] == [False]  # одно событие, а не пара каждую секунду
