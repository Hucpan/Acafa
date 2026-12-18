"""Проверка панели RISCO на месте (только чтение): python -m leak_monitor.risco_tool --host 192.168.1.50

Подключается один раз с введённым кодом, показывает тип панели и список зон (номер, название, состояние),
отключается. Ничего в панели не меняет. С --save-code (только Windows) сохраняет код в secrets.dat
для канала --bus, чтобы программа читала эту панель.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from .risco import RISCO_DEFAULT_PORT, RiscoAuthError, RiscoClient, RiscoError
from .secret_store import risco_code_key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RISCO: список зон (только чтение)")
    parser.add_argument("--host", required=True, help="IP-адрес панели")
    parser.add_argument("--port", type=int, default=RISCO_DEFAULT_PORT)
    parser.add_argument("--zones", default="1-64", help="какие зоны читать, например 1-150")
    parser.add_argument("--save-code", type=Path, metavar="ПАПКА", help="сохранить код в secrets.dat этой папки")
    parser.add_argument("--bus", type=int, default=1, help="номер канала в config.toml для --save-code")
    args = parser.parse_args(argv)
    first, _, last = args.zones.partition("-")
    zones = range(int(first), int(last or first) + 1)

    code = getpass.getpass("Код доступа к панели (не отображается): ").strip()
    client = RiscoClient(args.host, args.port, code)
    try:
        client.connect()
    except RiscoAuthError as error:
        print(f"Код не принят: {error}. Повторять не нужно — сначала проверьте код.", file=sys.stderr)
        return 3
    except (OSError, RiscoError) as error:
        print(f"Нет связи с {args.host}:{args.port}: {error}", file=sys.stderr)
        return 2
    try:
        print(f"Панель: {client.query('PNLCNF')}, прошивка: {client.query('FSVER?')}")
        print("зона  состояние  название")
        for zone in zones:
            if not client.zone_used(zone):
                continue
            state = client.zone_status(zone)
            if not state.present:
                continue
            mark = "ОТКРЫТА" if state.open else "закрыта"
            extra = " обход" if state.bypassed else ""
            print(f"{zone:4d}  {mark}{extra} [{state.raw}]  {client.zone_label(zone)}")
    except (OSError, RiscoError) as error:
        print(f"Связь прервалась: {error}", file=sys.stderr)
        return 2
    finally:
        client.close()

    if args.save_code is not None:
        from .secret_store import SecretStore

        SecretStore(args.save_code).update({risco_code_key(args.bus): code})
        print(f"Код сохранён для канала {args.bus} в {args.save_code}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
