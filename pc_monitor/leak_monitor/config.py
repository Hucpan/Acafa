"""Загрузка конфигурации из TOML-файла."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .i18n import msg
from .models import SENSOR_COUNT

MIN_MODBUS_ADDRESS = 1
MAX_MODBUS_ADDRESS = 247


class ConfigError(ValueError):
    """Ошибка в файле конфигурации."""


@dataclass(frozen=True)
class PollingConfig:
    baudrate: int = 19200
    response_timeout_s: float = 0.3  # сколько ждать ответа узла
    poll_interval_s: float = 1.0  # минимальная длительность круга опроса шины
    offline_after_failures: int = 3  # «нет связи» после N неответов подряд
    port_retry_max_s: float = 10.0  # максимальная пауза между попытками открыть порт


@dataclass(frozen=True)
class AlarmConfig:
    beep_frequency_hz: int = 1800
    beep_duration_ms: int = 400
    beep_pause_ms: int = 300


@dataclass(frozen=True)
class SensorPlacement:
    """Где нарисовать датчик на плане этажа (доли ширины/высоты картинки 0..1)."""

    number: int
    x: float
    y: float
    label: str


@dataclass(frozen=True)
class PlanConfig:
    image: Path
    sensors: tuple[SensorPlacement, ...]

    def label(self, sensor_number: int) -> str:
        for placement in self.sensors:
            if placement.number == sensor_number:
                return placement.label
        return ""


RISCO_DEFAULT_PORT = 1000
RISCO_MAX_ZONE = 512  # LightSYS Plus (RP432MP)


@dataclass(frozen=True)
class RiscoConfig:
    """Охранная панель RISCO вместо шины RS-485: читаем её зоны по сети, только чтение.

    floors: этаж → номера зон панели для датчиков 1–4 (0 — датчика нет).
    Код доступа хранится не здесь, а в secrets.dat (risco_code_<номер канала>).
    """

    host: str
    port: int = RISCO_DEFAULT_PORT
    floors: tuple[tuple[int, tuple[int, ...]], ...] = ()

    def zones_of(self, floor: int) -> tuple[int, ...]:
        return dict(self.floors).get(floor, ())


@dataclass(frozen=True)
class BusConfig:
    id: int
    name: str
    port: str
    zone: tuple[int, ...]  # все этажи, за которые отвечает шина (для отображения)
    installed: tuple[int, ...]  # этажи, где реально стоит узел (их и опрашиваем)
    risco: RiscoConfig | None = None  # не None — это панель RISCO, а не шина RS-485


@dataclass(frozen=True)
class SimulationConfig:
    sensor_mask: int = 0b0011  # в симуляторе у каждого узла подключены датчики 1–2


@dataclass(frozen=True)
class EmailConfig:
    """Уведомления на почту (SMTP). Пароль — не здесь, а в secrets.dat."""

    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    security: str = "starttls"  # starttls | ssl | none
    username: str = ""
    sender: str = ""
    recipients: tuple[str, ...] = ()


@dataclass(frozen=True)
class TelegramConfig:
    """Уведомления в Telegram на телефон. Токен бота — не здесь, а в secrets.dat."""

    enabled: bool = False
    chat_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class NotifyConfig:
    site_name: str = ""  # название здания в тексте уведомления
    on_leak: bool = True
    on_offline: bool = True
    on_restore: bool = False  # «высохло», «связь вернулась»
    on_ack: bool = False  # дежурный принял тревогу
    email: EmailConfig = field(default_factory=EmailConfig)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)


EMAIL_SECURITY = ("starttls", "ssl", "none")


@dataclass(frozen=True)
class SettingsAccess:
    pin_hash: str = ""  # sha256(соль + код); пусто — окно настроек без кода


@dataclass(frozen=True)
class UpdatesConfig:
    github_repo: str = ""  # «владелец/имя» публичного репозитория с выпусками; пусто — обновления выключены
    check_on_start: bool = True


@dataclass(frozen=True)
class AppConfig:
    polling: PollingConfig
    alarm: AlarmConfig
    plan: PlanConfig
    buses: tuple[BusConfig, ...]
    log_directory: Path
    simulation: SimulationConfig = field(default_factory=SimulationConfig)
    notify: NotifyConfig = field(default_factory=NotifyConfig)
    access: SettingsAccess = field(default_factory=SettingsAccess)
    updates: UpdatesConfig = field(default_factory=UpdatesConfig)

    def bus_of_floor(self, floor: int) -> BusConfig | None:
        for bus in self.buses:
            if floor in bus.zone:
                return bus
        return None


def parse_floors(items: list[int | str]) -> tuple[int, ...]:
    """Список этажей: числа и диапазоны вида "1-23"."""
    floors: list[int] = []
    for item in items:
        if isinstance(item, int):
            floors.append(item)
            continue
        text = str(item).strip()
        if "-" in text:
            first, last = (int(part) for part in text.split("-", 1))
            if first > last:
                raise ConfigError(msg("טווח קומות שגוי: {text}", text=text))
            floors.extend(range(first, last + 1))
        else:
            floors.append(int(text))
    for floor in floors:
        if not MIN_MODBUS_ADDRESS <= floor <= MAX_MODBUS_ADDRESS:
            raise ConfigError(msg("לא ניתן להשתמש בקומה {floor} ככתובת Modbus (1–247)", floor=floor))
    if len(set(floors)) != len(floors):
        raise ConfigError(msg("קומות חוזרות: {items}", items=items))
    return tuple(sorted(floors))


def _parse_risco(bus_id: object, raw: dict) -> RiscoConfig:
    host = str(raw.get("host", "")).strip()
    if not host:
        raise ConfigError(msg("ערוץ {bus}: חסרה כתובת IP של בקר RISCO", bus=bus_id))
    floors: list[tuple[int, tuple[int, ...]]] = []
    used: set[int] = set()
    for key, zones in dict(raw.get("floors", {})).items():
        (floor,) = parse_floors([str(key)])
        numbers = tuple(int(zone) for zone in _as_list(zones))
        if not numbers or len(numbers) > SENSOR_COUNT:
            raise ConfigError(
                msg("ערוץ {bus}, קומה {floor}: צריך 1–{count} אזורים", bus=bus_id, floor=floor, count=SENSOR_COUNT)
            )
        for zone in numbers:
            if not 0 <= zone <= RISCO_MAX_ZONE:
                raise ConfigError(msg("ערוץ {bus}: אזור {zone} לא קיים", bus=bus_id, zone=zone))
            if zone and zone in used:
                raise ConfigError(msg("ערוץ {bus}: אזור {zone} מופיע פעמיים", bus=bus_id, zone=zone))
            used.add(zone)
        floors.append((floor, numbers))
    if not floors:
        raise ConfigError(msg("ערוץ {bus}: אין אף קומה בטבלת האזורים של RISCO", bus=bus_id))
    return RiscoConfig(host=host, port=int(raw.get("port", RISCO_DEFAULT_PORT)), floors=tuple(sorted(floors)))


def _parse_bus(raw: dict) -> BusConfig:
    zone = parse_floors(_as_list(raw["zone"]))
    risco = _parse_risco(raw["id"], raw["risco"]) if "risco" in raw else None
    if "installed" in raw:
        installed = parse_floors(_as_list(raw["installed"]))
    elif risco is not None:
        installed = tuple(floor for floor, _ in risco.floors)
    else:
        installed = zone
    outside = set(installed) - set(zone)
    if outside:
        raise ConfigError(msg("ערוץ {bus}: הקומות {floors} מחוץ לטווח שלו", bus=raw["id"], floors=sorted(outside)))
    if risco is not None:
        unmapped = sorted(set(installed) - {floor for floor, _ in risco.floors})
        if unmapped:
            raise ConfigError(msg("ערוץ {bus}: לקומות {floors} אין אזורים של RISCO", bus=raw["id"], floors=unmapped))
    port = str(raw.get("port", ""))
    if risco is not None and not port:
        port = risco.host
    return BusConfig(
        id=int(raw["id"]),
        name=str(raw.get("name", "ערוץ {bus}".format(bus=raw["id"]))),
        port=port,
        zone=zone,
        installed=installed,
        risco=risco,
    )


def _as_list(value: object) -> list:
    return value if isinstance(value, list) else [value]


def load_config(path: Path) -> AppConfig:
    """Прочитать конфиг; относительные пути считаются от папки конфига."""
    with path.open("rb") as file:
        raw = tomllib.load(file)
    base = path.parent

    buses = tuple(_parse_bus(item) for item in raw.get("buses", []))
    if not buses:
        raise ConfigError(msg("אין אף ערוץ בהגדרות"))
    all_zone_floors = [floor for bus in buses for floor in bus.zone]
    if len(set(all_zone_floors)) != len(all_zone_floors):
        raise ConfigError(msg("טווחי הערוצים חופפים: קומה לא יכולה להיות בשני ערוצים"))
    if len({bus.id for bus in buses}) != len(buses):
        raise ConfigError(msg("מספרי ערוצים חוזרים"))

    plan_raw = raw.get("plan", {})
    sensors = tuple(
        SensorPlacement(
            number=int(item["number"]),
            x=float(item["x"]),
            y=float(item["y"]),
            label=str(item.get("label", "")),
        )
        for item in plan_raw.get("sensors", [])
    )

    return AppConfig(
        polling=PollingConfig(**raw.get("polling", {})),
        alarm=AlarmConfig(**raw.get("alarm", {})),
        plan=PlanConfig(image=base / plan_raw.get("image", "assets/floor_plan.webp"), sensors=sensors),
        buses=buses,
        log_directory=base / raw.get("log", {}).get("directory", "logs"),
        simulation=SimulationConfig(**raw.get("simulation", {})),
        notify=_parse_notify(raw.get("notify", {})),
        access=SettingsAccess(pin_hash=str(raw.get("settings", {}).get("pin_hash", ""))),
        updates=_parse_updates(raw.get("updates", {})),
    )


def _parse_updates(raw: dict) -> UpdatesConfig:
    repo = str(raw.get("github_repo", "")).strip()
    if repo and not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
        raise ConfigError(msg("שם מאגר לא תקין: {repo} (צריך בעלים/שם)", repo=repo))
    return UpdatesConfig(github_repo=repo, check_on_start=bool(raw.get("check_on_start", True)))


def _parse_notify(raw: dict) -> NotifyConfig:
    email_raw = dict(raw.get("email", {}))
    email_raw["recipients"] = tuple(str(item) for item in _as_list(email_raw.get("recipients", [])) if item)
    email = EmailConfig(**email_raw)
    if email.security not in EMAIL_SECURITY:
        raise ConfigError(
            msg("הצפנת דואר: {value} (צריך {options})", value=email.security, options=", ".join(EMAIL_SECURITY))
        )
    telegram_raw = dict(raw.get("telegram", {}))
    telegram_raw["chat_ids"] = tuple(str(item) for item in _as_list(telegram_raw.get("chat_ids", [])) if item)
    flags = {key: value for key, value in raw.items() if key not in ("email", "telegram")}
    return NotifyConfig(**flags, email=email, telegram=TelegramConfig(**telegram_raw))
