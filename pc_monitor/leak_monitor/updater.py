"""Обновления AltExFlood через GitHub Releases.

Как это работает:
  * в настройках указан публичный репозиторий вида «владелец/имя» (например Hucpan/AltExFlood);
  * программа спрашивает GitHub о последнем выпуске (releases/latest) и сравнивает его тег (v1.2.0)
    со своей версией;
  * если выпуск новее — скачивает из него файл AltExFlood-Setup-*.exe, сверяет SHA-256 с тем,
    что сообщает GitHub, и запускает установщик в тихом режиме;
  * установщик заменяет программу (настройки и журналы в %ProgramData%\\AltExFlood не трогает)
    и сам запускает новую версию.

Токены и пароли не нужны: публичные выпуски читаются без входа в GitHub.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .i18n import Msg, msg

logger = logging.getLogger(__name__)

LATEST_RELEASE_URL = "https://api.github.com/repos/{repo}/releases/latest"
DOWNLOAD_PREFIX = "https://github.com/"  # файлы выпусков отдаёт только сам GitHub
REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SETUP_ASSET = re.compile(r"^AltExFlood-Setup-[0-9][0-9A-Za-z.-]*\.exe$", re.IGNORECASE)
CHECKSUM_SUFFIX = ".sha256"
USER_AGENT = "AltExFlood-updater"
TIMEOUT_S = 20
CHUNK_SIZE = 256 * 1024
MAX_SETUP_SIZE = 300 * 1024 * 1024  # больше установщик быть не может — значит, файл не тот
MAX_CHECKSUM_SIZE = 4096
# язык программы → язык мастера установки (имена из [Languages] в AltExFlood.iss)
SETUP_LANGUAGES = {"he": "hebrew", "en": "english", "ru": "russian"}
SHELL_EXECUTE_OK = 32  # ShellExecuteW: больше 32 — запущено

Opener = Callable[..., Any]
Progress = Callable[[int, int], None]


class UpdateError(Exception):
    """Ошибка обновления; args[0] — понятный пользователю текст (Msg)."""

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""


@dataclass(frozen=True)
class Release:
    version: str
    asset_name: str
    asset_url: str
    size: int
    sha256: str
    notes: str = ""


def parse_version(text: str) -> tuple[int, ...]:
    """«v1.2.0» → (1, 2, 0). Хвост вида «-beta» не учитывается."""
    match = re.match(r"^\s*[vV]?(\d+(?:\.\d+)*)", text or "")
    if not match:
        raise ValueError(text)
    parts = [int(part) for part in match.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:  # 1.2 и 1.2.0 — одна версия
        parts.pop()
    return tuple(parts)


def is_newer(remote: str, local: str) -> bool:
    return parse_version(remote) > parse_version(local)


def valid_repo(repo: str) -> bool:
    return bool(REPO_PATTERN.match(repo or "")) and ".." not in repo


def _request(url: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})


def _error(error: Exception) -> UpdateError:
    if isinstance(error, UpdateError):
        return error
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 404:
            return UpdateError(msg("לא נמצאה גרסה במאגר. בדקו את שם המאגר ושיש בו Release."))
        return UpdateError(msg("שגיאת GitHub: {error}", error=f"HTTP {error.code}"))
    if isinstance(error, urllib.error.URLError | OSError | TimeoutError):
        return UpdateError(msg("אין חיבור לאינטרנט או לשרת: {error}", error=getattr(error, "reason", error)))
    return UpdateError(msg("תשובה לא תקינה מהשרת: {error}", error=error))


def fetch_latest(repo: str, opener: Opener = urllib.request.urlopen) -> Release:
    """Последний выпуск репозитория: версия, установщик и его SHA-256."""
    repo = (repo or "").strip()
    if not valid_repo(repo):
        raise UpdateError(msg("שם מאגר לא תקין: {repo} (צריך בעלים/שם)", repo=repo))
    try:
        with opener(_request(LATEST_RELEASE_URL.format(repo=repo)), timeout=TIMEOUT_S) as response:
            data = json.loads(response.read().decode("utf-8"))
        tag = str(data.get("tag_name", ""))
        parse_version(tag)
        assets = {str(item.get("name", "")): item for item in data.get("assets", [])}
        setup = next((item for name, item in assets.items() if SETUP_ASSET.match(name)), None)
        if setup is None:
            raise UpdateError(msg("בגרסה {version} אין קובץ התקנה AltExFlood-Setup", version=tag))
        url = str(setup.get("browser_download_url", ""))
        if not url.startswith(DOWNLOAD_PREFIX):
            raise UpdateError(msg("קישור הורדה לא מוכר"))
        sha256 = _asset_sha256(setup, assets, opener)
        return Release(
            version=tag.lstrip("vV"),
            asset_name=str(setup["name"]),
            asset_url=url,
            size=int(setup.get("size", 0)),
            sha256=sha256,
            notes=str(data.get("body") or "")[:2000],
        )
    except Exception as error:  # noqa: BLE001 — любая ошибка сети или формата → понятный текст
        raise _error(error) from error


def _asset_sha256(setup: dict, assets: dict[str, dict], opener: Opener) -> str:
    """SHA-256 установщика: из поля digest (GitHub считает его сам) или из файла <имя>.sha256."""
    digest = str(setup.get("digest") or "")
    if digest.lower().startswith("sha256:"):
        return digest.split(":", 1)[1].strip().lower()
    checksum = assets.get(str(setup["name"]) + CHECKSUM_SUFFIX)
    if checksum is not None:
        url = str(checksum.get("browser_download_url", ""))
        if url.startswith(DOWNLOAD_PREFIX):
            with opener(_request(url), timeout=TIMEOUT_S) as response:
                text = response.read(MAX_CHECKSUM_SIZE).decode("ascii", "replace")
            match = re.search(r"\b[0-9a-fA-F]{64}\b", text)
            if match:
                return match.group(0).lower()
    raise UpdateError(msg("לגרסה אין SHA-256 — לא בטוח להתקין אותה"))


def check(repo: str, current: str, opener: Opener = urllib.request.urlopen) -> Release | None:
    """Выпуск новее текущей версии или None, если обновлять нечего."""
    release = fetch_latest(repo, opener)
    return release if is_newer(release.version, current) else None


def download(
    release: Release,
    folder: Path,
    progress: Progress | None = None,
    opener: Opener = urllib.request.urlopen,
) -> Path:
    """Скачать установщик в папку и сверить SHA-256. Возвращает путь к готовому файлу."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / release.asset_name
    partial = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    done = 0
    try:
        with opener(_request(release.asset_url), timeout=TIMEOUT_S) as response, partial.open("wb") as file:
            while chunk := response.read(CHUNK_SIZE):
                done += len(chunk)
                if done > MAX_SETUP_SIZE:
                    raise UpdateError(msg("קובץ ההתקנה גדול מדי"))
                digest.update(chunk)
                file.write(chunk)
                if progress is not None:
                    progress(done, release.size)
        if digest.hexdigest() != release.sha256:
            raise UpdateError(msg("הקובץ שהורד פגום (SHA-256 לא תואם). נסו שוב."))
        partial.replace(target)
    except Exception as error:  # noqa: BLE001
        partial.unlink(missing_ok=True)
        raise _error(error) from error
    logger.info("Обновление %s скачано: %s", release.version, target)
    return target


def installer_arguments(language: str) -> str:
    """Тихая установка поверх старой версии; новая версия запускается сама (см. [Run] в AltExFlood.iss)."""
    setup_language = SETUP_LANGUAGES.get(language, SETUP_LANGUAGES["he"])
    return f"/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /LANG={setup_language}"


def launch_installer(path: Path, language: str) -> None:
    """Запустить установщик. Он просит права администратора (окно Windows «Да/Нет»)."""
    if sys.platform != "win32":
        raise UpdateError(msg("עדכון אוטומטי פועל רק ב-Windows"))
    import ctypes

    code = ctypes.windll.shell32.ShellExecuteW(None, "open", str(path), installer_arguments(language), None, 1)
    if code <= SHELL_EXECUTE_OK:
        raise UpdateError(msg("ההתקנה לא הופעלה (קוד {code}). אולי נלחץ «לא» בחלון ההרשאות.", code=code))
    logger.info("Запущен установщик обновления: %s", path)


def error_text(error: Exception) -> str | Msg:
    return error.args[0] if isinstance(error, UpdateError) and error.args else str(error)
