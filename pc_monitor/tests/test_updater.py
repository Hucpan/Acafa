"""Обновления через GitHub Releases: сеть подменена, настоящий GitHub не вызывается."""

from __future__ import annotations

import hashlib
import io
import json
import urllib.error

import pytest

from leak_monitor import i18n, updater
from leak_monitor.config import ConfigError, _parse_updates

SETUP = b"MZ fake installer bytes" * 100
SETUP_SHA = hashlib.sha256(SETUP).hexdigest()
REPO = "altex/altex-releases"
API = updater.LATEST_RELEASE_URL.format(repo=REPO)
SETUP_URL = "https://github.com/altex/altex-releases/releases/download/v1.2.0/AltExFlood-Setup-1.2.0.exe"


def release_json(**overrides) -> dict:
    setup = {
        "name": "AltExFlood-Setup-1.2.0.exe",
        "browser_download_url": SETUP_URL,
        "size": len(SETUP),
        "digest": f"sha256:{SETUP_SHA}",
    }
    setup.update(overrides.pop("setup", {}))
    data = {"tag_name": "v1.2.0", "body": "Что нового", "assets": [setup]}
    data.update(overrides)
    return data


class FakeWeb:
    """Подмена urlopen: адрес → байты ответа или исключение."""

    def __init__(self, pages: dict[str, bytes | Exception]) -> None:
        self.pages = pages
        self.requested: list[str] = []

    def __call__(self, request, timeout: float):
        url = request.full_url
        self.requested.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return io.BytesIO(page)


def web(data: dict, **extra: bytes | Exception) -> FakeWeb:
    return FakeWeb({API: json.dumps(data).encode(), SETUP_URL: SETUP, **extra})


@pytest.mark.parametrize(
    ("remote", "local", "newer"),
    [("v1.2.0", "1.1.0", True), ("1.1.0", "1.1.0", False), ("1.1", "1.1.0", False), ("1.10.0", "1.9.9", True)],
)
def test_version_compare(remote: str, local: str, newer: bool) -> None:
    assert updater.is_newer(remote, local) is newer


def test_fetch_latest_uses_github_digest() -> None:
    release = updater.fetch_latest(REPO, web(release_json()))
    assert release.version == "1.2.0"
    assert release.asset_name == "AltExFlood-Setup-1.2.0.exe"
    assert release.sha256 == SETUP_SHA


def test_checksum_file_when_no_digest() -> None:
    checksum_url = SETUP_URL + ".sha256"
    data = release_json(setup={"digest": None})
    data["assets"].append({"name": "AltExFlood-Setup-1.2.0.exe.sha256", "browser_download_url": checksum_url})
    fake = web(data, **{checksum_url: f"{SETUP_SHA}  AltExFlood-Setup-1.2.0.exe\n".encode()})
    assert updater.fetch_latest(REPO, fake).sha256 == SETUP_SHA


def test_release_without_checksum_is_refused() -> None:
    with pytest.raises(updater.UpdateError):
        updater.fetch_latest(REPO, web(release_json(setup={"digest": None})))


def test_foreign_download_link_is_refused() -> None:
    data = release_json(setup={"browser_download_url": "https://example.com/AltExFlood-Setup-1.2.0.exe"})
    with pytest.raises(updater.UpdateError):
        updater.fetch_latest(REPO, web(data))


def test_missing_release_gives_readable_error() -> None:
    fake = FakeWeb({API: urllib.error.HTTPError(API, 404, "Not Found", None, None)})
    i18n.set_language("ru")
    try:
        with pytest.raises(updater.UpdateError) as error:
            updater.fetch_latest(REPO, fake)
        assert "Версия не найдена" in str(error.value)
    finally:
        i18n.set_language("he")


@pytest.mark.parametrize("repo", ["", "altex", "https://github.com/a/b", "a/b/c", "../x"])
def test_bad_repo_names(repo: str) -> None:
    with pytest.raises(updater.UpdateError):
        updater.fetch_latest(repo, web(release_json()))


def test_check_returns_none_when_up_to_date() -> None:
    assert updater.check(REPO, "1.2.0", web(release_json())) is None
    assert updater.check(REPO, "1.1.0", web(release_json())) is not None


def test_download_verifies_checksum(tmp_path) -> None:
    fake = web(release_json())
    release = updater.fetch_latest(REPO, fake)
    seen: list[int] = []
    path = updater.download(release, tmp_path, lambda done, total: seen.append(done), fake)
    assert path.read_bytes() == SETUP
    assert seen[-1] == len(SETUP)


def test_damaged_download_is_deleted(tmp_path) -> None:
    fake = web(release_json())
    release = updater.fetch_latest(REPO, fake)
    fake.pages[SETUP_URL] = SETUP[:-1] + b"X"
    with pytest.raises(updater.UpdateError):
        updater.download(release, tmp_path, None, fake)
    assert list(tmp_path.iterdir()) == []


def test_installer_runs_silently_in_program_language() -> None:
    arguments = updater.installer_arguments("ru")
    assert "/SILENT" in arguments and "/LANG=russian" in arguments
    assert "/LANG=hebrew" in updater.installer_arguments("xx")


def test_updates_config() -> None:
    assert _parse_updates({}).github_repo == ""
    assert _parse_updates({"github_repo": " altex/releases ", "check_on_start": False}).check_on_start is False
    with pytest.raises(ConfigError):
        _parse_updates({"github_repo": "not a repo"})
