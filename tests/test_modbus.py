"""Unit and CLI tests for KOSTAL Modbus TCP config loading, register decoding, and framing."""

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

from energy_monitor.cli import kostal_main
from energy_monitor.config import load_system_config, parse_system_config, select_kostal_config
from energy_monitor.devices.kostal import KostalAdapter, KostalConfig
from energy_monitor.devices.modbus import (
    ModbusConfig,
    RegisterSpec,
    build_read_request,
    decode_cdab_float32,
    decode_cdab_uint32,
    decode_register,
    decode_string,
    decode_uint16,
    parse_read_response,
    read_telemetry,
)
from energy_monitor.logger import append_jsonl_file, format_jsonl_record, stream_adapter_jsonl


def _encode_cdab_float32(number: float) -> bytes:
    big_endian = struct.pack(">f", number)
    return big_endian[2:4] + big_endian[0:2]


def _write_config(
    directory: Path,
    host: str,
    port: int,
    unit_id: int = 71,
    timeout: float = 1.0,
    sunspec: bool = False,
) -> Path:
    path = directory / "config.toml"
    sunspec_flag = "true" if sunspec else "false"
    path.write_text(
        f'[devices.kostal]\ndriver = "kostal"\nlabel = "Roof Inverter"\n'
        f'host = "{host}"\nport = {port}\nunit_id = {unit_id}\n'
        f"sunspec = {sunspec_flag}\ntimeout = {timeout}\n",
        encoding="utf-8",
    )
    return path


@contextmanager
def _mock_modbus_server(responses: dict[int, bytes], accepts: int = 1) -> Iterator[tuple[str, int]]:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(accepts)
    host, port = server.getsockname()

    def _serve() -> None:
        with server:
            for _ in range(accepts):
                conn, _ = server.accept()
                with conn:
                    while True:
                        req = conn.recv(12)
                        if not req:
                            break
                        tid, _, _, unit_id, fc, addr, count = struct.unpack(">HHHBBHH", req)
                        payload = responses.get(addr, b"\x00" * (count * 2))
                        header = struct.pack(">HHHBB", tid, 0, len(payload) + 3, unit_id, fc)
                        conn.sendall(header + bytes([len(payload)]) + payload)

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    try:
        yield host, port
    finally:
        thread.join(timeout=2.0)


@trace("REQ-MODBUS")
def test_decode_cdab_float32_and_uint32() -> None:
    payload = _encode_cdab_float32(50.0)
    assert decode_cdab_float32(payload) == pytest.approx(50.0)
    u32_payload = struct.pack(">HH", 6, 0)
    assert decode_cdab_uint32(u32_payload) == 6
    assert decode_uint16(struct.pack(">H", 71)) == 71
    assert decode_string(b"PLENTICORE plus\x00\x00") == "PLENTICORE plus"


@trace("REQ-MODBUS")
def test_decode_rejects_wrong_byte_lengths() -> None:
    with pytest.raises(ValueError, match="float32 requires 4 bytes"):
        decode_cdab_float32(b"\x00\x01")
    with pytest.raises(ValueError, match="uint32 requires 4 bytes"):
        decode_cdab_uint32(b"\x00\x01")
    with pytest.raises(ValueError, match="uint16 requires 2 bytes"):
        decode_uint16(b"\x00\x01\x02")


@trace("REQ-MODBUS")
def test_decode_register_dispatches_all_kinds() -> None:
    assert decode_register(RegisterSpec("f", 100, 2, "float32"), _encode_cdab_float32(12.345)) == (
        12.35
    )
    assert decode_register(RegisterSpec("u32", 56, 2, "uint32"), struct.pack(">HH", 6, 0)) == 6
    assert decode_register(RegisterSpec("u16", 4, 1, "uint16"), struct.pack(">H", 71)) == 71
    assert decode_register(RegisterSpec("s", 6, 4, "string"), b"10535118") == "10535118"


@trace("REQ-MODBUS")
def test_build_and_parse_modbus_frames() -> None:
    req = build_read_request(unit_id=71, address=100, count=2, transaction_id=9)
    assert struct.unpack(">HHHBBHH", req) == (9, 0, 6, 71, 3, 100, 2)

    valid_frame = struct.pack(">HHHBBB", 9, 0, 7, 71, 3, 4) + b"\x11\x22\x33\x44"
    assert parse_read_response(valid_frame, expected_count=2) == b"\x11\x22\x33\x44"

    with pytest.raises(ValueError, match="short Modbus frame"):
        parse_read_response(b"\x00\x01", expected_count=1)

    exception_frame = struct.pack(">HHHBBB", 9, 0, 3, 71, 0x83, 2)
    with pytest.raises(ValueError, match="Modbus exception code 2"):
        parse_read_response(exception_frame, expected_count=2)

    mismatch_frame = struct.pack(">HHHBBB", 9, 0, 5, 71, 3, 2) + b"\x11\x22"
    with pytest.raises(ValueError, match="expected 4 payload bytes"):
        parse_read_response(mismatch_frame, expected_count=2)


@trace("REQ-CLI")
def test_parse_and_load_config_validates_fields(tmp_path: Path) -> None:
    cfg_path = _write_config(tmp_path, "192.0.2.88", 1502, unit_id=71, timeout=2.5)
    selected = select_kostal_config(load_system_config(cfg_path))
    assert selected == KostalConfig(
        device_id="kostal",
        label="Roof Inverter",
        modbus=ModbusConfig("192.0.2.88", 1502, 71, 2.5),
        sunspec=False,
    )

    with pytest.raises(ValueError, match=r"missing non-empty '\[devices\]' table"):
        parse_system_config("")
    with pytest.raises(ValueError, match="unknown keys"):
        parse_system_config(
            '[devices.k]\ndriver = "kostal"\nhost = "127.0.0.1"\n'
            "port = 1502\nunit_id = 71\nextra = 1\n"
        )
    with pytest.raises(ValueError, match=r"'devices\.k\.host'"):
        parse_system_config('[devices.k]\ndriver = "kostal"\nhost = ""\n')
    with pytest.raises(ValueError, match=r"'devices\.k\.port'"):
        parse_system_config('[devices.k]\ndriver = "kostal"\nhost = "127.0.0.1"\nport = 70000\n')
    with pytest.raises(ValueError, match=r"'devices\.k\.timeout'"):
        parse_system_config('[devices.k]\ndriver = "kostal"\nhost = "127.0.0.1"\ntimeout = 0\n')


@trace("REQ-CLI")
def test_cli_reads_from_config_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    responses = {152: _encode_cdab_float32(50.02)}
    with _mock_modbus_server(responses) as (host, port):
        cfg_path = _write_config(tmp_path, host, port)
        code = kostal_main(["--config", str(cfg_path), "--address", "152", "--json"])
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured == {"register_152": 50.02}


@trace("REQ-CLI")
def test_cli_handles_config_and_connection_failures(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    specs = (RegisterSpec("grid_frequency", 152, 2, "float32", "Hz"),)
    with _mock_modbus_server({152: _encode_cdab_float32(50.0)}) as (host, port):
        readings = read_telemetry(ModbusConfig(host, port, 71), specs)
    assert readings == {"grid_frequency": 50.0}

    missing_code = kostal_main(["--config", str(tmp_path / "missing.toml")])
    assert missing_code == 2
    assert "[ERR_CONFIG]" in capsys.readouterr().err

    unreachable_cfg = _write_config(tmp_path, "127.0.0.1", 1, timeout=0.1)
    conn_code = kostal_main(["--config", str(unreachable_cfg), "--address", "152"])
    assert conn_code == 1
    assert "[ERR_MODBUS]" in capsys.readouterr().err


@trace("REQ-LOG")
def test_format_and_append_jsonl_records(tmp_path: Path) -> None:
    line = format_jsonl_record({"grid_frequency": 50.0}, timestamp="2026-10-31T10:00:00Z")
    assert json.loads(line) == {"timestamp": "2026-10-31T10:00:00Z", "grid_frequency": 50.0}

    log_file = tmp_path / "logs" / "telemetry.jsonl"
    append_jsonl_file(log_file, line)
    append_jsonl_file(log_file, line)
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2

    specs = (RegisterSpec("grid_frequency", 152, 2, "float32", "Hz"),)
    adapter = KostalAdapter(
        device_id="kostal",
        label="KOSTAL",
        connection=ModbusConfig("127.0.0.1", 1502, 71),
        sunspec=False,
        registers=specs,
    )
    with pytest.raises(ValueError, match="interval must be positive"):
        next(stream_adapter_jsonl(adapter, interval=0))
    with pytest.raises(ValueError, match="max_samples must be at least 1"):
        next(stream_adapter_jsonl(adapter, interval=1.0, max_samples=0))


@trace("REQ-LOG")
def test_cli_continuous_logging_writes_jsonl_file(tmp_path: Path) -> None:
    responses = {152: _encode_cdab_float32(50.01)}
    log_file = tmp_path / "inverter.jsonl"
    with _mock_modbus_server(responses, accepts=1) as (host, port):
        cfg_path = _write_config(tmp_path, host, port)
        code = kostal_main(
            [
                "--config",
                str(cfg_path),
                "--address",
                "152",
                "--interval",
                "0.01",
                "--max-samples",
                "2",
                "--output",
                str(log_file),
            ]
        )
    assert code == 0
    records = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 2
    assert all(rec["register_152"] == 50.01 and "timestamp" in rec for rec in records)
