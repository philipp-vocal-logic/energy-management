"""Loading and validation of Modbus and SonnenBatterie TOML configuration."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from kostal_modbus.model import ModbusConfig, SonnenConfig

ALLOWED_MODBUS_KEYS = frozenset({"host", "port", "unit_id", "timeout"})
ALLOWED_SONNEN_KEYS = frozenset({"host", "port", "auth_token", "timeout"})


def _require_str(raw: dict[str, Any], key: str, section: str = "modbus") -> str:
    part = raw.get(key)
    if not isinstance(part, str) or not part.strip():
        raise ValueError(f"'{section}.{key}' must be a non-empty string")
    return part.strip()


def _require_int(
    raw: dict[str, Any], key: str, minimum: int, maximum: int, section: str = "modbus"
) -> int:
    part = raw.get(key)
    if not isinstance(part, int) or isinstance(part, bool) or not (minimum <= part <= maximum):
        raise ValueError(f"'{section}.{key}' must be an integer in {minimum}..{maximum}")
    return part


def _parse_timeout(raw: dict[str, Any], section: str = "modbus") -> float:
    part = raw.get("timeout", 3.0)
    if not isinstance(part, int | float) or isinstance(part, bool) or part <= 0:
        raise ValueError(f"'{section}.timeout' must be a positive number")
    return float(part)


def parse_config(text: str) -> ModbusConfig:
    """Parse and validate a TOML configuration string into a ModbusConfig."""
    parsed = tomllib.loads(text)
    table = parsed.get("modbus")
    if not isinstance(table, dict):
        raise ValueError("missing '[modbus]' table in configuration")
    unknown = sorted(set(table) - ALLOWED_MODBUS_KEYS)
    if unknown:
        raise ValueError(f"unknown keys in [modbus]: {unknown}")
    return ModbusConfig(
        host=_require_str(table, "host"),
        port=_require_int(table, "port", 1, 65535),
        unit_id=_require_int(table, "unit_id", 1, 255),
        timeout=_parse_timeout(table),
    )


def load_config(path: Path) -> ModbusConfig:
    """Load and validate a ModbusConfig from a TOML file."""
    return parse_config(path.read_text(encoding="utf-8"))


def parse_sonnen_config(text: str) -> SonnenConfig:
    """Parse and validate a TOML configuration string into a SonnenConfig."""
    parsed = tomllib.loads(text)
    table = parsed.get("sonnen")
    if not isinstance(table, dict):
        raise ValueError("missing '[sonnen]' table in configuration")
    unknown = sorted(set(table) - ALLOWED_SONNEN_KEYS)
    if unknown:
        raise ValueError(f"unknown keys in [sonnen]: {unknown}")
    port = table.get("port", 80)
    if port != 80 or isinstance(port, bool):
        port = _require_int(table, "port", 1, 65535, section="sonnen")
    return SonnenConfig(
        host=_require_str(table, "host", section="sonnen"),
        port=port,
        auth_token=_require_str(table, "auth_token", section="sonnen"),
        timeout=_parse_timeout(table, section="sonnen"),
    )


def load_sonnen_config(path: Path) -> SonnenConfig:
    """Load and validate a SonnenConfig from a TOML file."""
    return parse_sonnen_config(path.read_text(encoding="utf-8"))
