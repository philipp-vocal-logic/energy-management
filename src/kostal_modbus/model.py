"""Register definitions, connection settings, and CDAB decoders for KOSTAL Modbus."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Literal

Kind = Literal["float32", "uint16", "uint32", "string"]


@dataclass(frozen=True, slots=True)
class ModbusConfig:
    """Connection parameters for a KOSTAL inverter over Modbus TCP."""

    host: str
    port: int
    unit_id: int
    timeout: float = 3.0


@dataclass(frozen=True, slots=True)
class SonnenConfig:
    """Connection parameters for a SonnenBatterie over HTTP JSON API v2."""

    host: str
    port: int = 80
    auth_token: str = ""
    timeout: float = 3.0


@dataclass(frozen=True, slots=True)
class RegisterSpec:
    """Metadata for a single KOSTAL Modbus holding register block."""

    name: str
    address: int
    count: int
    kind: Kind
    unit: str = ""


DEFAULT_REGISTERS: tuple[RegisterSpec, ...] = (
    RegisterSpec("product_name", 768, 16, "string"),
    RegisterSpec("serial_number", 6, 8, "string"),
    RegisterSpec("inverter_state", 56, 2, "uint32"),
    RegisterSpec("total_dc_power", 100, 2, "float32", "W"),
    RegisterSpec("total_ac_active_power", 172, 2, "float32", "W"),
    RegisterSpec("grid_frequency", 152, 2, "float32", "Hz"),
    RegisterSpec("dc1_power", 260, 2, "float32", "W"),
    RegisterSpec("dc2_power", 270, 2, "float32", "W"),
    RegisterSpec("daily_yield", 322, 2, "float32", "Wh"),
    RegisterSpec("total_yield", 320, 2, "float32", "Wh"),
)


def decode_cdab_float32(payload: bytes) -> float:
    """Decode a 4-byte CDAB payload (low 16-bit word first, high 16-bit word second) as IEEE-754."""
    if len(payload) != 4:
        raise ValueError(f"float32 requires 4 bytes, got {len(payload)}")
    return float(struct.unpack(">f", payload[2:4] + payload[0:2])[0])


def decode_cdab_uint32(payload: bytes) -> int:
    """Decode a 4-byte CDAB payload (low 16-bit word first, high 16-bit word second) as uint32."""
    if len(payload) != 4:
        raise ValueError(f"uint32 requires 4 bytes, got {len(payload)}")
    low_word, high_word = struct.unpack(">HH", payload)
    return (high_word << 16) | low_word


def decode_uint16(payload: bytes) -> int:
    """Decode a 2-byte big-endian register payload as uint16."""
    if len(payload) != 2:
        raise ValueError(f"uint16 requires 2 bytes, got {len(payload)}")
    return int(struct.unpack(">H", payload)[0])


def decode_string(payload: bytes) -> str:
    """Decode null-padded ASCII register bytes into a string."""
    return payload.partition(b"\x00")[0].decode("ascii", errors="replace").strip()


def decode_register(spec: RegisterSpec, payload: bytes) -> float | int | str:
    """Decode raw register bytes according to the RegisterSpec kind."""
    if spec.kind == "float32":
        return round(decode_cdab_float32(payload), 2)
    if spec.kind == "uint32":
        return decode_cdab_uint32(payload)
    if spec.kind == "uint16":
        return decode_uint16(payload)
    return decode_string(payload)
