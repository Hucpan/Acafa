"""Точка входа AltExFlood.exe (PyInstaller собирает программу отсюда)."""

import sys

from leak_monitor.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
