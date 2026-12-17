"""Поток опроса одной шины RS-485: по кругу читает все установленные узлы."""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
from collections.abc import Callable

from .config import BusConfig, PollingConfig
from .i18n import Msg, msg
from .modbus_rtu import ModbusError, ModbusRtuMaster, Transport
from .models import SENSOR_COUNT, BusStatus, NodeFailure, NodeReading, now_local

logger = logging.getLogger(__name__)

REGISTER_COUNT = 3  # heartbeat, версия прошивки, маска датчиков
Message = NodeReading | NodeFailure | BusStatus


def read_node(master: ModbusRtuMaster, bus_id: int, floor: int) -> NodeReading:
    """Прочитать один узел: датчики (DI 0–3) и служебные регистры (IR 0–2)."""
    leaks = master.read_discrete_inputs(floor, 0, SENSOR_COUNT)
    heartbeat, firmware, mask = master.read_input_registers(floor, 0, REGISTER_COUNT)
    return NodeReading(
        bus_id=bus_id,
        floor=floor,
        leaks=tuple(leaks),
        heartbeat=heartbeat,
        firmware=firmware,
        sensor_mask=mask,
        timestamp=now_local(),
    )


class BusPoller(threading.Thread):
    """Один поток на шину; результаты складывает в общую очередь для GUI."""

    def __init__(
        self,
        bus: BusConfig,
        polling: PollingConfig,
        transport_factory: Callable[[], Transport],
        out: queue.Queue[Message],
    ) -> None:
        super().__init__(name=f"bus-{bus.id}", daemon=True)
        self._bus = bus
        self._polling = polling
        self._transport_factory = transport_factory
        self._out = out
        self._stop_event = threading.Event()
        self._transport: Transport | None = None
        self._master: ModbusRtuMaster | None = None
        self._port_ok: bool | None = None
        self._retry_delay_s = 1.0

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        logger.info("Шина %s (%s): старт опроса этажей %s", self._bus.id, self._bus.port, self._bus.installed)
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                pause = self.poll_cycle()
            except Exception:  # поток опроса не должен умирать ни при какой ошибке
                logger.exception("Шина %s: непредвиденная ошибка в цикле опроса", self._bus.id)
                self._close_port()
                pause = self._polling.poll_interval_s
            elapsed = time.monotonic() - started
            self._stop_event.wait(max(pause - elapsed, 0.0))
        self._close_port()

    def poll_cycle(self) -> float:
        """Один круг опроса. Возвращает желаемую длительность круга в секундах.

        Порт считается рабочим только после целого круга без ошибок порта. Если порт открывается,
        но сразу ломается (чужое устройство, «Write timeout»), пауза растёт 1 → 2 → 4… с, а в журнал
        не сыплются пары «порт открыт» / «порт потерян» каждую секунду.
        """
        if self._master is None and not self._open_port():
            self._report_all_failed(msg("פורט COM לא זמין"))
            return self._next_retry_delay()

        for floor in self._bus.installed:
            if self._stop_event.is_set():
                break
            assert self._master is not None
            try:
                self._out.put(read_node(self._master, self._bus.id, floor))
            except ModbusError as error:
                reason = error.args[0] if error.args and isinstance(error.args[0], Msg) else str(error)
                self._out.put(NodeFailure(self._bus.id, floor, reason, now_local()))
            except (OSError, ValueError) as error:  # SerialException наследует OSError
                logger.warning("Шина %s: порт потерян: %s", self._bus.id, error)
                self._close_port()
                self._set_port_status(False, msg("החיבור לפורט אבד: {error}", error=str(error)))
                self._report_all_failed(msg("החיבור לפורט COM אבד"))
                return self._next_retry_delay()

        self._set_port_status(True, msg("פורט {port} פתוח", port=self._bus.port))
        self._retry_delay_s = 1.0
        return self._polling.poll_interval_s

    def _next_retry_delay(self) -> float:
        delay = self._retry_delay_s
        self._retry_delay_s = min(self._retry_delay_s * 2, self._polling.port_retry_max_s)
        return delay

    def _open_port(self) -> bool:
        try:
            self._transport = self._transport_factory()
        except (OSError, ValueError) as error:
            self._set_port_status(False, msg("לא ניתן לפתוח את {port}: {error}", port=self._bus.port, error=str(error)))
            return False
        self._master = ModbusRtuMaster(self._transport, self._polling.response_timeout_s)
        return True

    def _close_port(self) -> None:
        if self._transport is not None:
            with contextlib.suppress(OSError):
                self._transport.close()
        self._transport = None
        self._master = None

    def _report_all_failed(self, reason: Msg) -> None:
        timestamp = now_local()
        for floor in self._bus.installed:
            self._out.put(NodeFailure(self._bus.id, floor, reason, timestamp))

    def _set_port_status(self, ok: bool, message: Msg) -> None:
        if ok == self._port_ok:
            return
        self._port_ok = ok
        (logger.info if ok else logger.error)("Шина %s: %s", self._bus.id, message)
        self._out.put(BusStatus(self._bus.id, ok, message, now_local()))
