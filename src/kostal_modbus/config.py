"""Loading and validation of Modbus connection TOML configuration."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from kostal_modbus.model import ModbusConfig

ALLOWED_MODBUS_KEYS = frozenset({"host", "port", "unit_id", "timeout"})


def _require_str(raw: dict[str, Any], key: str) -> str:
    part = raw.get(key)
    if not isinstance(part, str) or not part.strip():
        raise ValueError(f"'modbus.{key}' must be a non-empty string")
    return part.strip()


def _require_int(raw: dict[str, Any], key: str, minimum: int, maximum: int) -> int:
    part = raw.get(key)
    if not isinstance(part, int) or isinstance(part, bool) or not (minimum <= part <= maximum):
        raise ValueError(f"'modbus.{key}' must be an integer in {minimum}..{maximum}")
    return part


def _parse_timeout(raw: dict[str, Any]) -> float:
    part = raw.get("timeout", 3.0)
    if not isinstance(part, int | float) or isinstance(part, bool) or part <= 0:
        raise ValueError("'modbus.timeout' must be a positive number")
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
