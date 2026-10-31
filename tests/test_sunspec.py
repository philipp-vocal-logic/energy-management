"""Unit and CLI tests for SunSpec model discovery, block decoding, and persistent streaming."""

from __future__ import annotations

import json
import socket
import struct
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from trace_check import trace

from kostal_modbus.cli import main
from kostal_modbus.sunspec import (
    SunSpecBlock,
    decode_model_1,
    decode_model_113,
    decode_model_160,
    discover_sunspec_blocks,
)


def _encode_cdab_float32(number: float) -> bytes:
    big_endian = struct.pack(">f", number)
    return big_endian[2:4] + big_endian[0:2]


def _make_model_1_payload() -> bytes:
    buf = bytearray(132)
    buf[0:6] = b"KOSTAL"
    buf[32:49] = b"PLENTICORE plus10"
    buf[80:91] = b"02.21.23044"
    buf[96:109] = b"93558WFE00053"
    buf[128:130] = struct.pack(">H", 71)
    return bytes(buf)


def _make_model_113_payload() -> bytes:
    buf = bytearray(120)
    for offset in range(0, 120, 4):
        buf[offset : offset + 4] = _encode_cdab_float32(float("nan"))
    buf[0:4] = _encode_cdab_float32(5.4)
    buf[40:44] = _encode_cdab_float32(1218.0)
    buf[44:48] = _encode_cdab_float32(50.0)
    buf[60:64] = _encode_cdab_float32(27459458.0)
    buf[72:76] = _encode_cdab_float32(1298.0)
    buf[76:80] = _encode_cdab_float32(45.5)
    buf[92:94] = struct.pack(">H", 4)
    return bytes(buf)


def _make_model_160_payload() -> bytes:
    buf = bytearray(136)
    buf[0:8] = struct.pack(">4h", -2, -1, 0, 0)
    buf[12:14] = struct.pack(">H", 2)
    # MPPT 1 at reg offset 8 (byte 16)
    buf[16:18] = struct.pack(">H", 1)
    buf[34:40] = struct.pack(">3H", 139, 4211, 585)
    # MPPT 2 at reg offset 28 (byte 56) with unimplemented current 0xFFFF
    buf[56:58] = struct.pack(">H", 2)
    buf[74:80] = struct.pack(">3H", 0xFFFF, 5163, 714)
    return bytes(buf)


@contextmanager
def _mock_sunspec_server() -> Iterator[tuple[str, int]]:
    m1 = _make_model_1_payload()
    m113 = _make_model_113_payload()
    m160 = _make_model_160_payload()
    blocks: dict[int, bytes] = {
        40000: b"SunS",
        40002: struct.pack(">HH", 1, 66),
        40004: m1,
        40070: struct.pack(">HH", 113, 60),
        40072: m113,
        40132: struct.pack(">HH", 160, 68),
        40134: m160,
        40202: struct.pack(">HH", 0xFFFF, 0),
    }
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    host, port = server.getsockname()

    def _serve() -> None:
        with server:
            conn, _ = server.accept()
            with conn:
                while True:
                    req = conn.recv(12)
                    if not req:
                        break
                    tid, _, _, unit_id, fc, addr, count = struct.unpack(">HHHBBHH", req)
                    payload = blocks.get(addr, b"\x00" * (count * 2))
                    header = struct.pack(">HHHBB", tid, 0, len(payload) + 3, unit_id, fc)
                    conn.sendall(header + bytes([len(payload)]) + payload)

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    try:
        yield host, port
    finally:
        thread.join(timeout=2.0)


@trace("REQ-SUNSPEC")
def test_decode_sunspec_models_1_113_and_160() -> None:
    m1 = decode_model_1(_make_model_1_payload())
    assert m1["manufacturer"] == "KOSTAL"
    assert m1["product_name"] == "PLENTICORE plus10"
    assert m1["unit_id"] == 71

    m113 = decode_model_113(_make_model_113_payload())
    assert m113["total_ac_active_power"] == 1218.0
    assert m113["total_dc_power"] == 1298.0
    assert m113["cabinet_celsius"] == 45.5
    assert m113["operating_state"] == 4
    assert "phase_a_current" not in m113

    m160 = decode_model_160(_make_model_160_payload())
    assert m160["mppt1_voltage"] == 421.1
    assert m160["mppt1_current"] == 1.39
    assert m160["mppt1_power"] == 585.0
    assert "mppt2_current" not in m160
    assert m160["mppt2_power"] == 714.0

    with pytest.raises(ValueError, match="Model 1 requires"):
        decode_model_1(b"short")
    with pytest.raises(ValueError, match="Model 113 requires"):
        decode_model_113(b"short")
    with pytest.raises(ValueError, match="Model 160 header requires"):
        decode_model_160(b"short")


@trace("REQ-SUNSPEC")
def test_discover_and_stream_sunspec_over_persistent_socket(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg = tmp_path / "config.toml"
    log_file = tmp_path / "sunspec.jsonl"
    with _mock_sunspec_server() as (host, port):
        with socket.create_connection((host, port), timeout=1.0) as sock:
            discovered = discover_sunspec_blocks(sock, 71)
        assert discovered[1] == SunSpecBlock(1, 40004, 66)
        assert discovered[113] == SunSpecBlock(113, 40072, 60)
        assert discovered[160] == SunSpecBlock(160, 40134, 68)

    with _mock_sunspec_server() as (host, port):
        cfg.write_text(
            f'[modbus]\nhost = "{host}"\nport = {port}\nunit_id = 71\ntimeout = 1.0\n',
            encoding="utf-8",
        )
        code = main(
            [
                "--config",
                str(cfg),
                "--sunspec",
                "--interval",
                "0.01",
                "--max-samples",
                "2",
                "--output",
                str(log_file),
            ]
        )
    assert code == 0
    lines = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[0]["manufacturer"] == "KOSTAL"
    assert lines[0]["total_ac_active_power"] == 1218.0
    assert lines[1]["mppt1_power"] == 585.0
    assert capsys.readouterr().out == ""
