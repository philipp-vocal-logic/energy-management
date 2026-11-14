"""Parsing and validation of multi-device and daemon TOML configuration."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from energy_monitor.devices import DeviceConfig
from energy_monitor.devices.kostal import KostalConfig
from energy_monitor.devices.modbus import ModbusConfig
from energy_monitor.devices.sonnen import SonnenConfig
from energy_monitor.model import DaemonConfig

ALLOWED_ROOT_KEYS = frozenset({"daemon", "devices", "ui"})
ALLOWED_DAEMON_KEYS = frozenset({"host", "port", "poll_interval", "history_max_samples"})
ALLOWED_KOSTAL_KEYS = frozenset(
    {"driver", "label", "host", "port", "unit_id", "sunspec", "timeout"}
)
ALLOWED_SONNEN_KEYS = frozenset(
    {"driver", "label", "host", "port", "auth_token", "include_battery", "timeout"}
)


@dataclass(frozen=True, slots=True)
class SystemConfig:
    """Validated top-level configuration for daemon and device adapters."""

    daemon: DaemonConfig
    devices: tuple[DeviceConfig, ...]


def _check_unknown_keys(raw: Mapping[str, Any], allowed: frozenset[str], section: str) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ValueError(f"unknown keys in [{section}]: {unknown}")


def _require_str(raw: Mapping[str, Any], key: str, section: str, default: str | None = None) -> str:
    part = raw.get(key, default)
    if not isinstance(part, str) or not part.strip():
        raise ValueError(f"'{section}.{key}' must be a non-empty string")
    return part.strip()


def _require_int(
    raw: Mapping[str, Any],
    key: str,
    minimum: int,
    maximum: int,
    section: str,
    default: int | None = None,
) -> int:
    part = raw.get(key, default)
    if not isinstance(part, int) or isinstance(part, bool) or not (minimum <= part <= maximum):
        raise ValueError(f"'{section}.{key}' must be an integer in {minimum}..{maximum}")
    return part


def _require_positive_float(
    raw: Mapping[str, Any], key: str, section: str, default: float
) -> float:
    part = raw.get(key, default)
    if not isinstance(part, int | float) or isinstance(part, bool) or part <= 0:
        raise ValueError(f"'{section}.{key}' must be a positive number")
    return float(part)


def _require_bool(raw: Mapping[str, Any], key: str, section: str, default: bool) -> bool:
    part = raw.get(key, default)
    if not isinstance(part, bool):
        raise ValueError(f"'{section}.{key}' must be a boolean")
    return part


def parse_daemon_section(raw_daemon: Any) -> DaemonConfig:
    """Parse and validate an optional [daemon] TOML table."""
    if raw_daemon is None:
        return DaemonConfig()
    if not isinstance(raw_daemon, dict):
        raise ValueError("'[daemon]' must be a table")
    _check_unknown_keys(raw_daemon, ALLOWED_DAEMON_KEYS, "daemon")
    return DaemonConfig(
        host=_require_str(raw_daemon, "host", "daemon", default="127.0.0.1"),
        port=_require_int(raw_daemon, "port", 1, 65535, "daemon", default=8080),
        poll_interval=_require_positive_float(raw_daemon, "poll_interval", "daemon", 5.0),
        history_max_samples=_require_int(
            raw_daemon, "history_max_samples", 1, 100_000, "daemon", default=720
        ),
    )


def _parse_kostal_device(device_id: str, table: Mapping[str, Any]) -> KostalConfig:
    section = f"devices.{device_id}"
    _check_unknown_keys(table, ALLOWED_KOSTAL_KEYS, section)
    modbus = ModbusConfig(
        host=_require_str(table, "host", section),
        port=_require_int(table, "port", 1, 65535, section, default=1502),
        unit_id=_require_int(table, "unit_id", 1, 255, section, default=71),
        timeout=_require_positive_float(table, "timeout", section, 3.0),
    )
    return KostalConfig(
        device_id=device_id,
        label=_require_str(table, "label", section, default=f"KOSTAL ({device_id})"),
        modbus=modbus,
        sunspec=_require_bool(table, "sunspec", section, default=True),
    )


def _parse_sonnen_device(device_id: str, table: Mapping[str, Any]) -> SonnenConfig:
    section = f"devices.{device_id}"
    _check_unknown_keys(table, ALLOWED_SONNEN_KEYS, section)
    return SonnenConfig(
        device_id=device_id,
        label=_require_str(table, "label", section, default=f"SonnenBatterie ({device_id})"),
        host=_require_str(table, "host", section),
        port=_require_int(table, "port", 1, 65535, section, default=80),
        auth_token=_require_str(table, "auth_token", section),
        include_battery=_require_bool(table, "include_battery", section, default=False),
        timeout=_require_positive_float(table, "timeout", section, 3.0),
    )


def _parse_device_entry(device_id: str, table: Any) -> DeviceConfig:
    section = f"devices.{device_id}"
    if not device_id.strip() or not isinstance(table, dict):
        raise ValueError(f"'[{section}]' must be a table")
    driver = _require_str(table, "driver", section)
    if driver == "kostal":
        return _parse_kostal_device(device_id, table)
    if driver == "sonnen":
        return _parse_sonnen_device(device_id, table)
    raise ValueError(f"unsupported driver '{driver}' in [{section}]")


def parse_system_config(text: str) -> SystemConfig:
    """Parse and validate a TOML configuration string into a SystemConfig."""
    parsed = tomllib.loads(text)
    _check_unknown_keys(parsed, ALLOWED_ROOT_KEYS, "root")
    daemon = parse_daemon_section(parsed.get("daemon"))
    raw_devices = parsed.get("devices")
    if not isinstance(raw_devices, dict) or not raw_devices:
        raise ValueError("missing non-empty '[devices]' table in configuration")
    if "ui" in parsed and not isinstance(parsed["ui"], dict):
        raise ValueError("'[ui]' must be a table")
    devices = tuple(_parse_device_entry(dev_id, entry) for dev_id, entry in raw_devices.items())
    return SystemConfig(daemon=daemon, devices=devices)


def load_system_config(path: Path) -> SystemConfig:
    """Load and validate a SystemConfig from a TOML file."""
    return parse_system_config(path.read_text(encoding="utf-8"))


def select_kostal_config(config: SystemConfig, device_id: str | None = None) -> KostalConfig:
    """Select the requested (or sole) KostalConfig from SystemConfig."""
    matches = [
        dev
        for dev in config.devices
        if isinstance(dev, KostalConfig) and (device_id is None or dev.device_id == device_id)
    ]
    if len(matches) != 1:
        raise ValueError("expected exactly one matching 'kostal' device in configuration")
    return matches[0]


def select_sonnen_config(config: SystemConfig, device_id: str | None = None) -> SonnenConfig:
    """Select the requested (or sole) SonnenConfig from SystemConfig."""
    matches = [
        dev
        for dev in config.devices
        if isinstance(dev, SonnenConfig) and (device_id is None or dev.device_id == device_id)
    ]
    if len(matches) != 1:
        raise ValueError("expected exactly one matching 'sonnen' device in configuration")
    return matches[0]
