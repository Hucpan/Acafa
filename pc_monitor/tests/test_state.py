"""Тесты логики состояния этажей и тревог."""

from datetime import UTC, datetime, timedelta

from leak_monitor.models import NodeFailure, NodeReading
from leak_monitor.state import AlarmManager, Building, EventKind, FloorStatus, SensorStatus

T0 = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def reading(floor=1, leaks=(False, False, False, False), heartbeat=10, mask=0b0011, seconds=0):
    return NodeReading(1, floor, tuple(leaks), heartbeat, 1, mask, T0 + timedelta(seconds=seconds))


def failure(floor=1, seconds=0):
    return NodeFailure(1, floor, "нет ответа", T0 + timedelta(seconds=seconds))


def make_building():
    return Building([(1, 1, True), (2, 1, False)], offline_after_failures=3, sensor_labels={1: "חדר חשמל"})


def kinds(events):
    return [event.kind for event in events]


def test_first_contact_then_ok():
    building = make_building()
    assert building.floors[1].status is FloorStatus.WAITING
    events = building.apply_reading(reading())
    assert kinds(events) == [EventKind.FIRST_CONTACT]
    assert building.floors[1].status is FloorStatus.OK
    assert building.floors[1].sensors == [
        SensorStatus.DRY,
        SensorStatus.DRY,
        SensorStatus.NOT_CONNECTED,
        SensorStatus.NOT_CONNECTED,
    ]


def test_leak_stays_red_until_dry():
    building = make_building()
    building.apply_reading(reading())
    events = building.apply_reading(reading(leaks=(True, False, False, False)))
    assert kinds(events) == [EventKind.LEAK]
    assert "חדר חשמל" in events[0].message
    assert building.floors[1].status is FloorStatus.LEAK
    # вода держится — повторных событий нет, этаж красный
    assert building.apply_reading(reading(leaks=(True, False, False, False))) == []
    assert building.floors[1].status is FloorStatus.LEAK
    events = building.apply_reading(reading())
    assert kinds(events) == [EventKind.DRIED]
    assert building.floors[1].status is FloorStatus.OK


def test_leak_on_first_reading_is_alarm():
    building = make_building()
    events = building.apply_reading(reading(leaks=(False, True, False, False)))
    assert kinds(events) == [EventKind.FIRST_CONTACT, EventKind.LEAK]


def test_disconnected_sensor_bit_is_ignored():
    building = make_building()
    events = building.apply_reading(reading(leaks=(False, False, True, False)))
    assert EventKind.LEAK not in kinds(events)


def test_offline_after_three_failures_only_once():
    building = make_building()
    building.apply_reading(reading())
    assert building.apply_failure(failure()) == []
    assert building.apply_failure(failure()) == []
    events = building.apply_failure(failure())
    assert kinds(events) == [EventKind.OFFLINE]
    assert building.floors[1].status is FloorStatus.OFFLINE
    assert building.apply_failure(failure()) == []
    events = building.apply_reading(reading(heartbeat=20))
    assert kinds(events) == [EventKind.ONLINE]


def test_never_answered_node_goes_offline():
    building = make_building()
    for _ in range(2):
        building.apply_failure(failure())
    assert kinds(building.apply_failure(failure())) == [EventKind.OFFLINE]


def test_single_failure_resets_after_success():
    building = make_building()
    building.apply_reading(reading())
    building.apply_failure(failure())
    building.apply_failure(failure())
    building.apply_reading(reading(heartbeat=11))
    assert building.apply_failure(failure()) == []
    assert building.floors[1].online is True


def test_leak_has_priority_over_offline():
    building = make_building()
    building.apply_reading(reading(leaks=(True, False, False, False)))
    for _ in range(3):
        building.apply_failure(failure())
    assert building.floors[1].status is FloorStatus.LEAK


def test_reboot_detected_but_not_on_wrap():
    building = make_building()
    building.apply_reading(reading(heartbeat=500))
    assert kinds(building.apply_reading(reading(heartbeat=3))) == [EventKind.REBOOT]
    building.apply_reading(reading(heartbeat=65530))
    assert building.apply_reading(reading(heartbeat=2)) == []


def test_sensor_mask_change_is_logged():
    building = make_building()
    building.apply_reading(reading(mask=0b0011))
    events = building.apply_reading(reading(mask=0b0001))
    assert kinds(events) == [EventKind.SENSOR_MASK]


def test_not_installed_floor_ignores_messages():
    building = make_building()
    assert building.apply_reading(reading(floor=2)) == []
    assert building.apply_failure(failure(floor=2)) == []
    assert building.floors[2].status is FloorStatus.NOT_INSTALLED


def test_alarm_latches_until_acknowledged():
    building = make_building()
    alarms = AlarmManager()
    building.apply_reading(reading())
    new = alarms.register(building.apply_reading(reading(leaks=(True, False, False, False))))
    assert len(new) == 1 and alarms.sound_required
    # вода высохла, но звук продолжается до «Принято»
    alarms.register(building.apply_reading(reading()))
    assert alarms.sound_required
    assert alarms.is_pending(1, 1)
    assert len(alarms.acknowledge()) == 1
    assert not alarms.sound_required


def test_new_leak_after_ack_sounds_again():
    building = make_building()
    alarms = AlarmManager()
    building.apply_reading(reading())
    alarms.register(building.apply_reading(reading(leaks=(True, False, False, False))))
    alarms.acknowledge()
    # тот же датчик всё ещё мокрый — повторной тревоги нет
    assert alarms.register(building.apply_reading(reading(leaks=(True, False, False, False)))) == []
    # сработал второй датчик — новая тревога
    new = alarms.register(building.apply_reading(reading(leaks=(True, True, False, False))))
    assert [event.sensor for event in new] == [2]
    assert alarms.sound_required
