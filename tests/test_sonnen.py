"""Unit and CLI tests for SonnenBatterie config loading, payload decoding, and streaming."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from trace_check import trace

from energy_monitor.cli import sonnen_main
from energy_monitor.config import load_system_config, parse_system_config, select_sonnen_config
from energy_monitor.devices.sonnen import (
    BATTERY_PATH,
    LATEST_PATH,
    SonnenConfig,
    decode_battery_payload,
    decode_latest_payload,
    read_sonnen_telemetry,
)


def _sample_latest_payload() -> dict[str, Any]:
    return {
        "Consumption_W": 854,
        "FullChargeCapacity": 9667,
        "GridFeedIn_W": 8,
        "Pac_total_W": -477,
        "Production_W": 1331,
        "RSOC": 16,
        "SetPoint_W": -477,
        "Timestamp": "2026-10-31 12:13:17",
        "USOC": 9,
        "ic_status": {
            "Eclipse Led": {"Eclipse Status": "0x01 - ONGRID_READY"},
            "nrbatterymodules": 2,
            "secondssincefullcharge": 71146,
            "statebms": "ready",
            "statecorecontrolmodule": "ongrid",
            "stateinverter": "running",
        },
    }


def _sample_battery_payload() -> dict[str, Any]:
    return {
        "cyclecount": 439.0,
        "usableremainingcapacity": 8.217,
        "systemdcvoltage": 206.06,
        "systemcurrent": 2.205,
        "minimumcelltemperature": 19.95,
        "maximumcelltemperature": 21.95,
        "minimumcellvoltage": 3.218,
        "maximumcellvoltage": 3.224,
    }


def _write_sonnen_config(
    directory: Path,
    host: str,
    port: int,
    auth_token: str = "secret-token",
    timeout: float = 1.0,
) -> Path:
    path = directory / "config.toml"
    path.write_text(
        f'[devices.sonnen]\ndriver = "sonnen"\nlabel = "Home Battery"\n'
        f'host = "{host}"\nport = {port}\n'
        f'auth_token = "{auth_token}"\ntimeout = {timeout}\n',
        encoding="utf-8",
    )
    return path


@contextmanager
def _mock_sonnen_server(
    expected_token: str = "secret-token",
    status_code: int = 200,
    raw_body: bytes | None = None,
) -> Iterator[tuple[str, int]]:
    routes = {
        LATEST_PATH: json.dumps(_sample_latest_payload()).encode("utf-8"),
        BATTERY_PATH: json.dumps(_sample_battery_payload()).encode("utf-8"),
    }

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers.get("Auth-Token") != expected_token:
                self.send_response(401)
                self.end_headers()
                return
            payload = raw_body if raw_body is not None else routes.get(self.path, b"{}")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    host, port = server.server_address
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield str(host), int(port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


@trace("REQ-SONNEN")
def test_parse_and_load_sonnen_config(tmp_path: Path) -> None:
    cfg_path = _write_sonnen_config(tmp_path, "192.0.2.89", 80, "tok-123", 2.0)
    selected = select_sonnen_config(load_system_config(cfg_path))
    assert selected == SonnenConfig(
        device_id="sonnen",
        label="Home Battery",
        host="192.0.2.89",
        port=80,
        auth_token="tok-123",
        include_battery=False,
        timeout=2.0,
    )

    with pytest.raises(ValueError, match="unknown keys"):
        parse_system_config(
            '[devices.s]\ndriver = "sonnen"\nhost = "1.2.3.4"\nauth_token = "t"\nextra = 1\n'
        )
    with pytest.raises(ValueError, match=r"'devices\.s\.auth_token'"):
        parse_system_config('[devices.s]\ndriver = "sonnen"\nhost = "1.2.3.4"\nauth_token = " "\n')
    with pytest.raises(ValueError, match=r"'devices\.s\.port'"):
        parse_system_config(
            '[devices.s]\ndriver = "sonnen"\nhost = "1.2.3.4"\nport = 0\nauth_token = "t"\n'
        )


@trace("REQ-SONNEN")
def test_decode_sonnen_latest_and_battery_payloads() -> None:
    latest = decode_latest_payload(_sample_latest_payload())
    assert latest["consumption_w"] == 854
    assert latest["production_w"] == 1331
    assert latest["pac_total_w"] == -477
    assert latest["rsoc"] == 16
    assert latest["state_bms"] == "ready"
    assert latest["eclipse_status"] == "0x01 - ONGRID_READY"

    battery = decode_battery_payload(_sample_battery_payload())
    assert battery["cycle_count"] == 439.0
    assert battery["min_cell_voltage"] == 3.218
    assert battery["max_cell_celsius"] == 21.95

    with pytest.raises(ValueError, match="missing required Sonnen latest"):
        decode_latest_payload({})
    with pytest.raises(ValueError, match="missing required Sonnen battery"):
        decode_battery_payload({})


@trace("REQ-SONNEN")
def test_sonnen_cli_reads_and_streams_telemetry(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    log_file = tmp_path / "sonnen.jsonl"
    with _mock_sonnen_server() as (host, port):
        cfg_path = _write_sonnen_config(tmp_path, host, port)
        assert sonnen_main(["--config", str(cfg_path), "--battery", "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["consumption_w"] == 854
        assert out["cycle_count"] == 439.0

        assert (
            sonnen_main(
                [
                    "--config",
                    str(cfg_path),
                    "--interval",
                    "0.01",
                    "--max-samples",
                    "2",
                    "--output",
                    str(log_file),
                ]
            )
            == 0
        )
    records = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 2
    assert all(rec["rsoc"] == 16 and "timestamp" in rec for rec in records)


@trace("REQ-SONNEN")
def test_sonnen_error_handling(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert sonnen_main(["--config", str(tmp_path / "missing.toml")]) == 2
    assert "[ERR_CONFIG]" in capsys.readouterr().err

    with _mock_sonnen_server(expected_token="other") as (host, port):
        cfg_path = _write_sonnen_config(tmp_path, host, port, auth_token="wrong")
        assert sonnen_main(["--config", str(cfg_path)]) == 1
        assert "[ERR_SONNEN]" in capsys.readouterr().err

    bad_cfg = SonnenConfig("sonnen", "Sonnen", "127.0.0.1", 80, "secret-token", False, 1.0)
    with _mock_sonnen_server(raw_body=b"not-json") as (host, port):
        bad_cfg = SonnenConfig("sonnen", "Sonnen", host, port, "secret-token", False, 1.0)
        with pytest.raises(ValueError, match="invalid JSON"):
            read_sonnen_telemetry(bad_cfg)
