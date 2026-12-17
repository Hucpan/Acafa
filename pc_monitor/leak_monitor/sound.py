"""Звуковая тревога: прерывистый сигнал через динамик Windows, пока не нажато «Принято»."""

from __future__ import annotations

import logging
import sys
import threading

from .config import AlarmConfig

logger = logging.getLogger(__name__)


class AlarmSound:
    def __init__(self, config: AlarmConfig) -> None:
        self._config = config
        self._active = threading.Event()
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="alarm-sound", daemon=True)
        self._thread.start()

    def set_active(self, active: bool) -> None:
        if active and not self._active.is_set():
            logger.info("Звуковая тревога включена")
            self._active.set()
        elif not active and self._active.is_set():
            logger.info("Звуковая тревога выключена")
            self._active.clear()

    def close(self) -> None:
        self._stopped.set()
        self._active.set()  # разбудить поток, чтобы он завершился

    def _loop(self) -> None:
        while not self._stopped.is_set():
            self._active.wait()
            if self._stopped.is_set():
                break
            self._beep()
            self._stopped.wait(self._config.beep_pause_ms / 1000)

    def _beep(self) -> None:
        if sys.platform == "win32":
            import winsound

            try:
                winsound.Beep(self._config.beep_frequency_hz, self._config.beep_duration_ms)
                return
            except RuntimeError:
                logger.warning("winsound.Beep недоступен, использую системный звук")
                winsound.MessageBeep(winsound.MB_ICONHAND)
        else:
            sys.stdout.write("\a")
            sys.stdout.flush()
        self._stopped.wait(self._config.beep_duration_ms / 1000)
