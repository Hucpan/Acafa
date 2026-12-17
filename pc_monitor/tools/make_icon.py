"""Иконка AltExFlood (assets/altexflood.ico): белая капля на синем скруглённом квадрате, все размеры Windows."""

from pathlib import Path

from leak_monitor.theme import droplet_logo

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
ICON_COLOR = "#0ea5e9"


def main() -> None:
    target = Path(__file__).resolve().parent.parent / "assets" / "altexflood.ico"
    big = droplet_logo(256, ICON_COLOR)
    big.save(target, sizes=[(size, size) for size in SIZES])
    big.save(target.with_suffix(".png"))
    print(f"Иконка: {target}")


if __name__ == "__main__":
    main()
