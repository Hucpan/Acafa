"""Заготовки в папке фирмы: новые копируются, нетронутые обновляются, свои файлы фирмы не трогаются."""

from __future__ import annotations

import hashlib

from leak_monitor import app_paths


def make_defaults(folder, plan: bytes, config: bytes = b"[buses]\n") -> None:
    (folder / "assets").mkdir(parents=True, exist_ok=True)
    (folder / "assets" / "floor_plan_neat.png").write_bytes(plan)
    (folder / "config.toml").write_bytes(config)


def test_first_run_copies_everything(tmp_path) -> None:
    source, target = tmp_path / "v1", tmp_path / "data"
    make_defaults(source, b"plan v1")
    assert sorted(app_paths.sync_defaults(source, target)) == ["assets/floor_plan_neat.png", "config.toml"]
    assert (target / "assets" / "floor_plan_neat.png").read_bytes() == b"plan v1"


def test_untouched_plan_is_updated_but_config_never(tmp_path) -> None:
    v1, v2, target = tmp_path / "v1", tmp_path / "v2", tmp_path / "data"
    make_defaults(v1, b"plan v1", b"config v1")
    app_paths.sync_defaults(v1, target)
    (target / "config.toml").write_bytes(b"firm settings")
    make_defaults(v2, b"plan v2", b"config v2")
    assert app_paths.sync_defaults(v2, target) == ["assets/floor_plan_neat.png"]
    assert (target / "assets" / "floor_plan_neat.png").read_bytes() == b"plan v2"
    assert (target / "config.toml").read_bytes() == b"firm settings"


def test_firm_own_plan_is_kept(tmp_path) -> None:
    v1, v2, target = tmp_path / "v1", tmp_path / "v2", tmp_path / "data"
    make_defaults(v1, b"plan v1")
    app_paths.sync_defaults(v1, target)
    (target / "assets" / "floor_plan_neat.png").write_bytes(b"firm plan")
    make_defaults(v2, b"plan v2")
    assert app_paths.sync_defaults(v2, target) == []
    assert (target / "assets" / "floor_plan_neat.png").read_bytes() == b"firm plan"


def test_plan_from_old_version_without_manifest_is_updated(tmp_path, monkeypatch) -> None:
    old = b"plan shipped by 1.0.0"
    monkeypatch.setitem(app_paths.PREVIOUSLY_SHIPPED, "assets/floor_plan_neat.png", (hashlib.sha256(old).hexdigest(),))
    source, target = tmp_path / "v2", tmp_path / "data"
    (target / "assets").mkdir(parents=True)
    (target / "assets" / "floor_plan_neat.png").write_bytes(old)
    make_defaults(source, b"plan v2")
    assert "assets/floor_plan_neat.png" in app_paths.sync_defaults(source, target)
    assert (target / "assets" / "floor_plan_neat.png").read_bytes() == b"plan v2"


def test_settings_of_old_name_are_moved_once(tmp_path) -> None:
    old, new = tmp_path / "AltEx", tmp_path / "AltExFlood"
    (old / "logs").mkdir(parents=True)
    (old / "updates").mkdir()
    (old / "config.toml").write_bytes(b"firm settings")
    (old / "secrets.dat").write_bytes(b"secret")
    (old / "logs" / "events.csv").write_bytes(b"log")
    (old / "updates" / "AltEx-Setup-1.1.0.exe").write_bytes(b"exe")
    new.mkdir()
    (new / "ui_settings.json").write_bytes(b'{"language": "ru"}')  # его пишет установщик
    (old / "ui_settings.json").write_bytes(b"old")
    copied = app_paths.migrate_legacy_data(new)
    assert sorted(copied) == ["config.toml", "logs/events.csv", "secrets.dat"]
    assert (new / "config.toml").read_bytes() == b"firm settings"
    assert (new / "ui_settings.json").read_bytes() == b'{"language": "ru"}'
    assert (old / "config.toml").exists()  # старая папка не трогается
    (new / "config.toml").unlink()
    assert app_paths.migrate_legacy_data(new) == []  # второй раз ничего не переносится
    assert not (new / "config.toml").exists()


def test_no_old_folder_nothing_to_move(tmp_path) -> None:
    assert app_paths.migrate_legacy_data(tmp_path / "AltExFlood") == []
    assert (tmp_path / "AltExFlood" / app_paths.MIGRATION_MARKER).exists()
