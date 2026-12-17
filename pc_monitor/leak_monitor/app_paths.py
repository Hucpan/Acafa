"""Где лежат файлы программы AltExFlood.

Из исходников (python -m leak_monitor) всё берётся из папки проекта, как раньше.
В установленной программе (AltExFlood.exe, собранной PyInstaller):
  * файлы программы — в Program Files, только чтение;
  * настройки фирмы — в %ProgramData%\\AltExFlood: config.toml, план этажа, журналы, тема окна.
    При первом запуске туда копируются заготовки; обновление программы их не трогает.
  * до 1.2.0 программа называлась AltEx: настройки из %ProgramData%\\AltEx один раз переносятся в новую папку.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

APP_NAME = "AltExFlood"
LEGACY_APP_NAMES = ("AltEx",)  # прежние имена программы: их настройки переносятся
MIGRATION_MARKER = ".migrated.json"
MIGRATION_SKIP = {"updates"}  # старые установщики переносить незачем
APP_VERSION = "1.2.0"  # единственное место версии: отсюда её берут программа и установщик
CONFIG_NAME = "config.toml"
DEMO_CONFIG_NAME = "config.demo.toml"
DEFAULTS_DIR = "defaults"  # заготовки внутри сборки
ICON_NAME = "altexflood.ico"
DEFAULTS_MANIFEST = ".defaults.json"  # какие заготовки (и какой версии) программа положила в папку фирмы
# заготовки из версий до 1.1.0, у которых ещё не было .defaults.json: их тоже можно обновлять
PREVIOUSLY_SHIPPED = {
    "assets/floor_plan_neat.png": ("82c32dd676da8f10dcc63c0f57f4d3911d7183cee290de99b23586160cf05b39",),
}


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def bundle_dir() -> Path:
    """Папка с файлами сборки (_internal у PyInstaller) или папка проекта."""
    return Path(getattr(sys, "_MEIPASS", project_dir()))


def data_dir() -> Path:
    """Папка настроек и журналов фирмы."""
    if not is_frozen():
        return project_dir()
    root = os.environ.get("PROGRAMDATA") or str(Path.home() / "AppData" / "Local")
    return Path(root) / APP_NAME


def icon_path() -> Path:
    return bundle_dir() / "assets" / ICON_NAME


def ensure_data_files() -> Path:
    """Создать папку настроек и разложить заготовки. Возвращает папку.

    Новых файлов нет — копируются. Заготовки, которые фирма не меняла (план этажа, демо-конфиг),
    заменяются новыми версиями из обновления. Что фирма поменяла сама — не трогается,
    а config.toml (её настройки) не заменяется никогда.
    """
    target = data_dir()
    if not is_frozen():
        return target
    migrate_legacy_data(target)
    sync_defaults(bundle_dir() / DEFAULTS_DIR, target)
    return target


def migrate_legacy_data(target: Path) -> list[str]:
    """Один раз скопировать настройки из папки прежнего имени программы (AltEx → AltExFlood).

    Копируются только файлы, которых в новой папке ещё нет; старая папка остаётся как есть.
    Возвращает список скопированных файлов.
    """
    marker = target / MIGRATION_MARKER
    if marker.exists():
        return []
    copied: list[str] = []
    source_name = ""
    for name in LEGACY_APP_NAMES:
        source = target.parent / name
        if source == target or not source.is_dir():
            continue
        source_name = name
        for item in sorted(source.rglob("*")):
            relative = item.relative_to(source)
            if not item.is_file() or relative.parts[0] in MIGRATION_SKIP:
                continue
            destination = target / relative
            if destination.exists():
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, destination)
            copied.append(relative.as_posix())
        break
    target.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"from": source_name, "files": len(copied)}), encoding="utf-8")
    return copied


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sync_defaults(source: Path, target: Path) -> list[str]:
    """Разложить заготовки из source в target. Возвращает список скопированных или обновлённых файлов."""
    manifest_path = target / DEFAULTS_MANIFEST
    try:
        shipped: dict[str, str] = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        shipped = {}
    known = dict(shipped)
    changed = []
    for item in sorted(source.rglob("*")):
        if not item.is_file():
            continue
        relative = item.relative_to(source).as_posix()
        destination = target / relative
        new_hash = _sha256(item)
        if destination.exists():
            if relative == CONFIG_NAME:
                continue  # настройки фирмы — только её
            current = _sha256(destination)
            if current == new_hash:
                shipped.setdefault(relative, new_hash)
                continue
            untouched = current == shipped.get(relative) or current in PREVIOUSLY_SHIPPED.get(relative, ())
            if not untouched:
                continue  # фирма поставила свой файл
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)
        shipped[relative] = new_hash
        changed.append(relative)
    if shipped != known or not manifest_path.exists():
        target.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(shipped, ensure_ascii=False, indent=2), encoding="utf-8")
    return changed


def default_config(demo: bool) -> Path:
    if is_frozen():
        return data_dir() / (DEMO_CONFIG_NAME if demo else CONFIG_NAME)
    return project_dir() / ("config.building.toml" if demo else CONFIG_NAME)


def updates_dir() -> Path:
    """Куда скачиваются установщики обновлений."""
    return data_dir() / "updates"
