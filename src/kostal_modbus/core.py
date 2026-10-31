"""Modbus TCP client for reading holding registers from a KOSTAL inverter."""

from __future__ import annotations

import socket
import struct
from collections.abc import Sequence

from kostal_modbus.model import ModbusConfig, RegisterSpec, decode_register

READ_HOLDING_FC = 3
MBAP_HEADER_LEN = 7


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


def read_telemetry(
    connection: ModbusConfig,
    registers: Sequence[RegisterSpec],
) -> dict[str, float | int | str]:
    """Connect to the inverter over TCP and decode each requested RegisterSpec."""
    results: dict[str, float | int | str] = {}
    with socket.create_connection(
        (connection.host, connection.port), timeout=connection.timeout
    ) as sock:
        for number, spec in enumerate(registers, start=1):
            raw = read_holding_bytes(
                sock, connection.unit_id, spec.address, spec.count, transaction_id=number
            )
            results[spec.name] = decode_register(spec, raw)
    return results
