"""KOSTAL solar inverter SunSpec block decoding and persistent Modbus TCP adapter."""

from __future__ import annotations

import math
import socket
import struct
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from energy_monitor.devices.modbus import (
    DEFAULT_REGISTERS,
    ModbusConfig,
    RegisterSpec,
    decode_cdab_float32,
    decode_string,
    decode_uint16,
    read_holding_bytes,
    read_registers_on_socket,
)
from energy_monitor.model import CallbackSession, PollSession, ReadingValue

SUNSPEC_BASE = 40000
SUNSPEC_MAGIC = b"SunS"
SUNSPEC_END_MODEL = 0xFFFF

MODEL_113_FLOATS: tuple[tuple[str, int, str], ...] = (
    ("ac_current", 0, "A"),
    ("phase_a_current", 2, "A"),
    ("phase_b_current", 4, "A"),
    ("phase_c_current", 6, "A"),
    ("phase_a_voltage", 14, "V"),
    ("phase_b_voltage", 16, "V"),
    ("phase_c_voltage", 18, "V"),
    ("total_ac_active_power", 20, "W"),
    ("grid_frequency", 22, "Hz"),
    ("total_ac_apparent_power", 24, "VA"),
    ("total_ac_reactive_power", 26, "var"),
    ("power_factor", 28, ""),
    ("total_yield", 30, "Wh"),
    ("total_dc_power", 36, "W"),
    ("cabinet_celsius", 38, "C"),
    ("heatsink_celsius", 40, "C"),
)


@dataclass(frozen=True, slots=True)
class KostalConfig:
    """Configuration for a KOSTAL inverter device instance."""

    device_id: str
    label: str
    modbus: ModbusConfig
    sunspec: bool = True


@dataclass(frozen=True, slots=True)
class SunSpecBlock:
    """Location of a discovered SunSpec model payload block."""

    model_id: int
    address: int
    length: int


def discover_sunspec_blocks(
    sock: socket.socket, unit_id: int, base_address: int = SUNSPEC_BASE
) -> dict[int, SunSpecBlock]:
    """Verify the 'SunS' header at base_address and walk the SunSpec model header chain."""
    magic = read_holding_bytes(sock, unit_id, base_address, 2)
    if magic != SUNSPEC_MAGIC:
        raise ValueError(f"missing SunSpec magic at {base_address}: {magic!r}")
    blocks: dict[int, SunSpecBlock] = {}
    cursor = base_address + 2
    while True:
        header = read_holding_bytes(sock, unit_id, cursor, 2)
        model_id, length = struct.unpack(">HH", header)
        if model_id == SUNSPEC_END_MODEL or length == 0:
            break
        blocks[model_id] = SunSpecBlock(model_id=model_id, address=cursor + 2, length=length)
        cursor += 2 + length
    return blocks


def decode_model_1(payload: bytes) -> dict[str, ReadingValue]:
    """Decode SunSpec Model 1 (Common) block into manufacturer, model, version, and serial."""
    if len(payload) < 130:
        raise ValueError(f"Model 1 requires at least 130 bytes, got {len(payload)}")
    return {
        "manufacturer": decode_string(payload[0:32]),
        "product_name": decode_string(payload[32:64]),
        "firmware_version": decode_string(payload[80:96]),
        "serial_number": decode_string(payload[96:128]),
        "unit_id": decode_uint16(payload[128:130]),
    }


def decode_model_113(payload: bytes) -> dict[str, ReadingValue]:
    """Decode SunSpec Model 113 (Three-Phase Float Inverter) contiguous payload."""
    if len(payload) < 120:
        raise ValueError(f"Model 113 requires 120 bytes, got {len(payload)}")
    readings: dict[str, ReadingValue] = {}
    for name, reg_offset, _ in MODEL_113_FLOATS:
        byte_offset = reg_offset * 2
        number = decode_cdab_float32(payload[byte_offset : byte_offset + 4])
        if not math.isnan(number):
            readings[name] = round(number, 2)
    state = decode_uint16(payload[46 * 2 : 47 * 2])
    if state != 0xFFFF:
        readings["operating_state"] = state
    return readings


def _decode_mppt_module(
    chunk: bytes, scale_factors: tuple[int, int, int]
) -> dict[str, ReadingValue]:
    module_id = decode_uint16(chunk[0:2])
    raw_values = struct.unpack(">3H", chunk[18:24])
    labels = ("current", "voltage", "power")
    return {
        f"mppt{module_id}_{label}": round(raw * (10.0**sf), 2)
        for label, raw, sf in zip(labels, raw_values, scale_factors, strict=True)
        if raw != 0xFFFF
    }


def decode_model_160(payload: bytes) -> dict[str, ReadingValue]:
    """Decode SunSpec Model 160 (Multiple MPPT Inverter Extension) contiguous payload."""
    if len(payload) < 16:
        raise ValueError(f"Model 160 header requires 16 bytes, got {len(payload)}")
    dca_sf, dcv_sf, dcw_sf, _ = struct.unpack(">4h", payload[0:8])
    module_count = decode_uint16(payload[12:14])
    readings: dict[str, ReadingValue] = {}
    for num in range(module_count):
        base = (8 + num * 20) * 2
        if base + 40 <= len(payload):
            readings.update(
                _decode_mppt_module(payload[base : base + 40], (dca_sf, dcv_sf, dcw_sf))
            )
    return readings


def read_sunspec_snapshot(
    sock: socket.socket,
    unit_id: int,
    blocks: dict[int, SunSpecBlock],
    static_identity: dict[str, ReadingValue] | None = None,
) -> dict[str, ReadingValue]:
    """Read SunSpec telemetry using 1 contiguous read per active model (113 and 160)."""
    readings: dict[str, ReadingValue] = dict(static_identity or {})
    if 113 in blocks:
        blk = blocks[113]
        readings.update(
            decode_model_113(read_holding_bytes(sock, unit_id, blk.address, blk.length))
        )
    if 160 in blocks:
        blk = blocks[160]
        readings.update(
            decode_model_160(read_holding_bytes(sock, unit_id, blk.address, blk.length))
        )
    return readings


@dataclass(frozen=True, slots=True)
class KostalAdapter:
    """DeviceAdapter reading KOSTAL telemetry over a persistent Modbus TCP socket."""

    device_id: str
    label: str
    connection: ModbusConfig
    sunspec: bool = True
    registers: Sequence[RegisterSpec] = DEFAULT_REGISTERS
    kind: str = "inverter"

    @contextmanager
    def connect(self) -> Iterator[PollSession]:
        """Connect TCP socket once and yield either a SunSpec or holding-register session."""
        unit_id = self.connection.unit_id
        with socket.create_connection(
            (self.connection.host, self.connection.port), timeout=self.connection.timeout
        ) as sock:
            if not self.sunspec:
                yield CallbackSession(
                    lambda: read_registers_on_socket(sock, unit_id, self.registers)
                )
                return
            blocks = discover_sunspec_blocks(sock, unit_id)
            identity = (
                decode_model_1(
                    read_holding_bytes(sock, unit_id, blocks[1].address, blocks[1].length)
                )
                if 1 in blocks
                else {}
            )
            yield CallbackSession(lambda: read_sunspec_snapshot(sock, unit_id, blocks, identity))
