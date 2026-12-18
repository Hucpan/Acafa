"""Запуск: python -m leak_monitor [--config config.toml] [--simulate] [--demo].

В установленной программе это AltExFlood.exe с теми же ключами."""

from __future__ import annotations

import argparse
import logging
import queue
import subprocess
import sys
import tkinter as tk
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import app_paths, clipboard, i18n, updater
from .config import AppConfig, BusConfig, ConfigError, load_config
from .event_log import EventLog
from .gui import LeakMonitorApp
from .notify import Notifier
from .poller import BusPoller, Message
from .secret_store import SecretStore, risco_code_key
from .simulator import SimulatedBuilding, SimulatedTransport
from .sound import AlarmSound
from .state import Building

LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 10
ERROR_ALREADY_EXISTS = 183
_instance_mutex = None  # держим ссылку, пока программа работает


def show_error(title: str, text: str) -> None:
    """Сообщение об ошибке: у AltExFlood.exe нет консоли, поэтому окно."""
    print(f"{title}: {text}", file=sys.stderr)
    try:
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, text)
        root.destroy()
    except tk.TclError:
        pass


def release_instance_lock() -> None:
    global _instance_mutex
    if _instance_mutex and sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.CloseHandle(_instance_mutex)
    _instance_mutex = None


def already_running() -> bool:
    """Вторая копия программы мешала бы первой опрашивать COM-порты."""
    global _instance_mutex
    if sys.platform != "win32":
        return False
    import ctypes

    kernel32 = ctypes.windll.kernel32
    # имя от AltEx: старая и новая программа не запустятся вместе
    _instance_mutex = kernel32.CreateMutexW(None, False, "Global\\AltExLeakMonitor")
    return kernel32.GetLastError() == ERROR_ALREADY_EXISTS


def setup_logging(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        directory / "leak_monitor.log", maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    handlers: list[logging.Handler] = [file_handler]
    if sys.stderr is not None:  # у AltExFlood.exe без консоли stderr нет
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        handlers.append(console)
    logging.basicConfig(level=logging.INFO, handlers=handlers)


def build_building(config: AppConfig) -> Building:
    floors = [(floor, bus.id, floor in bus.installed) for bus in config.buses for floor in bus.zone]
    labels = {placement.number: placement.label for placement in config.plan.sensors}
    return Building(floors, config.polling.offline_after_failures, labels)


def make_transport_factory(bus: BusConfig, config: AppConfig, simulation: SimulatedBuilding | None):
    if simulation is not None:
        return lambda: SimulatedTransport(simulation, bus.installed)

    from .transport import SerialTransport

    return lambda: SerialTransport(bus.port, config.polling.baudrate)


def make_poller(bus: BusConfig, config: AppConfig, simulation, secrets: SecretStore, messages):
    """Шина RS-485 или (без симуляции) панель RISCO, которую только читаем."""
    if bus.risco is not None and simulation is None:
        from .risco import RiscoPoller

        return RiscoPoller(bus, config.polling, lambda: secrets.get(risco_code_key(bus.id)), messages)
    return BusPoller(bus, config.polling, make_transport_factory(bus, config, simulation), messages)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{app_paths.APP_NAME}: мониторинг протечек по RS-485 / Modbus RTU")
    parser.add_argument("--config", type=Path, default=None, help="путь к config.toml")
    parser.add_argument("--simulate", action="store_true", help="без железа: виртуальные узлы")
    parser.add_argument("--demo", action="store_true", help="демо: всё здание в симуляции")
    args = parser.parse_args(argv)
    if args.demo:
        args.simulate = True
    if args.config is None:
        args.config = app_paths.default_config(args.demo)

    i18n.load_language(args.config.parent / i18n.SETTINGS_FILE)  # язык окон ошибок до загрузки конфига
    if not args.simulate and already_running():
        show_error(app_paths.APP_NAME, i18n.t("התוכנה כבר פועלת במחשב זה."))
        return 1
    try:
        app_paths.ensure_data_files()
        config = load_config(args.config)
    except (OSError, ConfigError, KeyError, ValueError) as error:
        show_error(i18n.t("{app} — שגיאה בהגדרות", app=app_paths.APP_NAME), f"{args.config}\n\n{error}")
        return 2

    setup_logging(config.log_directory)
    log = logging.getLogger("leak_monitor")
    log.info("Старт. Конфиг: %s, симуляция: %s", args.config, args.simulate)

    simulation = None
    if args.simulate:
        installed = [floor for bus in config.buses for floor in bus.installed]
        simulation = SimulatedBuilding(installed, config.simulation.sensor_mask)

    messages: queue.Queue[Message] = queue.Queue()
    secrets = SecretStore(args.config.parent)
    pollers = [make_poller(bus, config, simulation, secrets, messages) for bus in config.buses if bus.installed]
    sound = AlarmSound(config.alarm)
    notifier = Notifier(config.notify, secrets.load)

    def shutdown() -> None:
        log.info("Остановка мониторинга")
        for poller in pollers:
            poller.stop()
        sound.close()
        notifier.close()

    def restart() -> None:
        """Перезапуск после сохранения настроек: та же программа с теми же ключами."""
        log.info("Перезапуск после изменения настроек")
        shutdown()
        release_instance_lock()
        command = [sys.executable] if app_paths.is_frozen() else [sys.executable, "-m", "leak_monitor"]
        subprocess.Popen([*command, *(argv if argv is not None else sys.argv[1:])], close_fds=True)
        root.destroy()

    def install_update(setup: Path) -> None:
        """Обновление: сначала запускаем установщик (если Windows не дала прав — ничего не останавливаем),
        потом останавливаем опрос и закрываемся, чтобы установщик мог заменить файлы."""
        updater.launch_installer(setup, i18n.language())
        log.info("Выход для установки обновления %s", setup.name)
        shutdown()
        release_instance_lock()
        root.destroy()

    root = tk.Tk()
    clipboard.install(root)
    icon = app_paths.icon_path()
    if icon.exists():
        root.iconbitmap(default=str(icon))
    LeakMonitorApp(
        root,
        config,
        build_building(config),
        messages,
        EventLog(config.log_directory),
        sound,
        simulation,
        shutdown,
        config_path=args.config,
        notifier=notifier,
        secrets=secrets,
        on_restart=restart,
        on_install_update=install_update,
    )
    for poller in pollers:
        poller.start()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
