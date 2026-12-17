# Сборка AltExFlood.exe: запустить packaging\build.bat (он вызывает build.ps1)
# Папка с программой (не один файл): быстрее стартует и реже ловит ложные срабатывания антивирусов.
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
BUILD = ROOT / "build" / "altexflood"

# версия exe берётся из программы (leak_monitor/app_paths.py), шаблон — packaging/version_info.txt
sys.path.insert(0, str(ROOT))
from leak_monitor.app_paths import APP_VERSION  # noqa: E402

numbers = tuple(int(part) for part in APP_VERSION.split("."))
numbers = (numbers + (0, 0, 0, 0))[:4]
VERSION_FILE = BUILD / "version_info.txt"
VERSION_FILE.parent.mkdir(parents=True, exist_ok=True)
VERSION_FILE.write_text(
    (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8").format(numbers=numbers, version=APP_VERSION),
    encoding="utf-8",
)

a = Analysis(
    [str(ROOT / "packaging" / "altexflood_main.py")],
    pathex=[str(ROOT)],
    datas=[
        (str(ROOT / "assets" / "altexflood.ico"), "assets"),
        (str(BUILD / "defaults"), "defaults"),
    ],
    hiddenimports=["serial.tools.list_ports"],
    excludes=["pytest", "ruff", "numpy"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AltExFlood",
    icon=str(ROOT / "assets" / "altexflood.ico"),
    version=str(VERSION_FILE),
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="AltExFlood")
