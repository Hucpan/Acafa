"""Журнал событий: CSV-файл на каждый день (открывается в Excel) + системный лог."""

from __future__ import annotations

import csv
import logging
from pathlib import Path

from .i18n import t
from .state import Event

logger = logging.getLogger("events")

CSV_HEADER = ("זמן", "סוג", "קומה", "חיישן", "תיאור")


class EventLog:
    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._directory.mkdir(parents=True, exist_ok=True)

    def path_for(self, event: Event) -> Path:
        return self._directory / f"events-{event.timestamp:%Y-%m-%d}.csv"

    def write(self, event: Event) -> None:
        level = logging.WARNING if event.is_alarm else logging.INFO
        logger.log(level, "%s", event.message)
        path = self.path_for(event)
        is_new = not path.exists()
        try:
            # utf-8-sig — чтобы Excel правильно показал кириллицу
            with path.open("a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as file:
                writer = csv.writer(file)
                if is_new:
                    writer.writerow([t(column) for column in CSV_HEADER])
                writer.writerow(
                    (
                        event.timestamp.isoformat(timespec="seconds"),
                        event.kind.value,
                        event.floor if event.floor is not None else "",
                        event.sensor if event.sensor is not None else "",
                        event.message,
                    )
                )
        except OSError:
            logger.exception("Не удалось записать событие в %s", path)
