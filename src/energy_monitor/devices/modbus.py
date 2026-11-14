"""Modbus TCP FC03 client framing, holding register specs, and CDAB binary decoders."""

from __future__ import annotations

import socket
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from energy_monitor.model import ReadingValue

Kind = Literal["float32", "uint16", "uint32", "string"]

READ_HOLDING_FC = 3
MBAP_HEADER_LEN = 7


@dataclass(frozen=True, slots=True)
class ModbusConfig:
    """Connection parameters for a Modbus TCP endpoint."""

    host: str
    port: int
    unit_id: int
    timeout: float = 3.0


@dataclass(frozen=True, slots=True)
class RegisterSpec:
    """Metadata for a single Modbus holding register block."""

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


def decode_register(spec: RegisterSpec, payload: bytes) -> ReadingValue:
    """Decode raw register bytes according to the RegisterSpec kind."""
    if spec.kind == "float32":
        return round(decode_cdab_float32(payload), 2)
    if spec.kind == "uint32":
        return decode_cdab_uint32(payload)
    if spec.kind == "uint16":
        return decode_uint16(payload)
    return decode_string(payload)


def build_read_request(unit_id: int, address: int, count: int, transaction_id: int = 1) -> bytes:
    """Build a Modbus TCP Function Code 0x03 (Read Holding Registers) frame."""
    return struct.pack(">HHHBBHH", transaction_id, 0, 6, unit_id, READ_HOLDING_FC, address, count)


def parse_read_response(frame: bytes, expected_count: int) -> bytes:
    """Validate a Modbus TCP response frame and return the register payload bytes."""
    if len(frame) < MBAP_HEADER_LEN + 2:
        raise ValueError(f"short Modbus frame: {len(frame)} bytes")
    function_code = frame[MBAP_HEADER_LEN]
    if function_code & 0x80:
        exception_code = frame[MBAP_HEADER_LEN + 1]
        raise ValueError(f"Modbus exception code {exception_code}")
    byte_count = frame[MBAP_HEADER_LEN + 1]
    expected_bytes = expected_count * 2
    payload = frame[MBAP_HEADER_LEN + 2 : MBAP_HEADER_LEN + 2 + byte_count]
    if byte_count != expected_bytes or len(payload) != expected_bytes:
        raise ValueError(f"expected {expected_bytes} payload bytes, got {len(payload)}")
    return payload


def _recv_exact(sock: socket.socket, length: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < length:
        chunk = sock.recv(length - len(chunks))
        if not chunk:
            raise ValueError(f"socket closed after {len(chunks)} of {length} bytes")
        chunks.extend(chunk)
    return bytes(chunks)


def read_holding_bytes(
    sock: socket.socket, unit_id: int, address: int, count: int, transaction_id: int = 1
) -> bytes:
    """Send a Read Holding Registers request over an open socket and return the payload bytes."""
    sock.sendall(build_read_request(unit_id, address, count, transaction_id))
    header = _recv_exact(sock, MBAP_HEADER_LEN)
    _, _, length, _ = struct.unpack(">HHHB", header)
    body = _recv_exact(sock, length - 1)
    return parse_read_response(header + body, count)


def read_registers_on_socket(
    sock: socket.socket, unit_id: int, registers: Sequence[RegisterSpec]
) -> dict[str, ReadingValue]:
    """Read and decode each requested RegisterSpec over an already open TCP socket."""
    return {
        spec.name: decode_register(
            spec, read_holding_bytes(sock, unit_id, spec.address, spec.count, transaction_id=number)
        )
        for number, spec in enumerate(registers, start=1)
    }


def read_telemetry(
    connection: ModbusConfig,
    registers: Sequence[RegisterSpec],
) -> dict[str, ReadingValue]:
    """Connect over TCP once and decode each requested RegisterSpec."""
    with socket.create_connection(
        (connection.host, connection.port), timeout=connection.timeout
    ) as sock:
        return read_registers_on_socket(sock, connection.unit_id, registers)
