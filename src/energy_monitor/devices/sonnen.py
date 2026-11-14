"""SonnenBatterie HTTP JSON API v2 client, decoders, and persistent keep-alive adapter."""

from __future__ import annotations

import http.client
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from energy_monitor.model import CallbackSession, PollSession, ReadingValue

LATEST_PATH = "/api/v2/latestdata"
BATTERY_PATH = "/api/v2/battery"

LATEST_FIELDS: tuple[tuple[str, str], ...] = (
    ("consumption_w", "Consumption_W"),
    ("production_w", "Production_W"),
    ("pac_total_w", "Pac_total_W"),
    ("grid_feed_in_w", "GridFeedIn_W"),
    ("set_point_w", "SetPoint_W"),
    ("rsoc", "RSOC"),
    ("usoc", "USOC"),
    ("full_charge_capacity_wh", "FullChargeCapacity"),
    ("device_timestamp", "Timestamp"),
)

IC_STATUS_FIELDS: tuple[tuple[str, str], ...] = (
    ("battery_modules", "nrbatterymodules"),
    ("seconds_since_full_charge", "secondssincefullcharge"),
    ("state_bms", "statebms"),
    ("state_core_control", "statecorecontrolmodule"),
    ("state_inverter", "stateinverter"),
)

BATTERY_FIELDS: tuple[tuple[str, str], ...] = (
    ("cycle_count", "cyclecount"),
    ("usable_remaining_capacity_ah", "usableremainingcapacity"),
    ("system_dc_voltage", "systemdcvoltage"),
    ("system_current_a", "systemcurrent"),
    ("min_cell_celsius", "minimumcelltemperature"),
    ("max_cell_celsius", "maximumcelltemperature"),
    ("min_cell_voltage", "minimumcellvoltage"),
    ("max_cell_voltage", "maximumcellvoltage"),
)


@dataclass(frozen=True, slots=True)
class SonnenConfig:
    """Connection parameters for a SonnenBatterie over HTTP JSON API v2."""

    device_id: str
    label: str
    host: str
    port: int = 80
    auth_token: str = ""
    include_battery: bool = False
    timeout: float = 3.0


def _copy_fields(
    source: Mapping[str, Any],
    mapping: tuple[tuple[str, str], ...],
    target: dict[str, ReadingValue],
) -> None:
    for out_key, src_key in mapping:
        reading = source.get(src_key)
        if isinstance(reading, int | float | str) and not isinstance(reading, bool):
            target[out_key] = round(reading, 3) if isinstance(reading, float) else reading


def decode_latest_payload(payload: Mapping[str, Any]) -> dict[str, ReadingValue]:
    """Extract normalized telemetry measurements from a Sonnen /api/v2/latestdata dict."""
    if "Consumption_W" not in payload or "RSOC" not in payload:
        raise ValueError("missing required Sonnen latest telemetry fields")
    readings: dict[str, ReadingValue] = {}
    _copy_fields(payload, LATEST_FIELDS, readings)
    ic_status = payload.get("ic_status")
    if isinstance(ic_status, Mapping):
        _copy_fields(ic_status, IC_STATUS_FIELDS, readings)
        eclipse = ic_status.get("Eclipse Led")
        if isinstance(eclipse, Mapping) and isinstance(eclipse.get("Eclipse Status"), str):
            readings["eclipse_status"] = eclipse["Eclipse Status"]
    return readings


def decode_battery_payload(payload: Mapping[str, Any]) -> dict[str, ReadingValue]:
    """Extract normalized BMS health and cell metrics from a Sonnen /api/v2/battery dict."""
    if "cyclecount" not in payload:
        raise ValueError("missing required Sonnen battery telemetry fields")
    readings: dict[str, ReadingValue] = {}
    _copy_fields(payload, BATTERY_FIELDS, readings)
    return readings


def request_sonnen_json(
    conn: http.client.HTTPConnection, path: str, auth_token: str
) -> dict[str, Any]:
    """Send an authenticated GET request to the SonnenBatterie and parse the JSON object."""
    headers = {"Auth-Token": auth_token, "Accept": "application/json"}
    conn.request("GET", path, headers=headers)
    response = conn.getresponse()
    body = response.read()
    if response.status != 200:
        raise ValueError(f"Sonnen HTTP {response.status} on {path}")
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as failure:
        raise ValueError(f"invalid JSON from {path}: {failure}") from failure
    if not isinstance(parsed, dict):
        raise ValueError(f"expected JSON object from {path}")
    return parsed


def read_sonnen_snapshot(
    conn: http.client.HTTPConnection, auth_token: str, include_battery: bool = False
) -> dict[str, ReadingValue]:
    """Read one telemetry snapshot over an open HTTPConnection."""
    readings = decode_latest_payload(request_sonnen_json(conn, LATEST_PATH, auth_token))
    if include_battery:
        readings.update(decode_battery_payload(request_sonnen_json(conn, BATTERY_PATH, auth_token)))
    return readings


def read_sonnen_telemetry(
    connection: SonnenConfig, include_battery: bool | None = None
) -> dict[str, ReadingValue]:
    """Connect to the SonnenBatterie HTTP API v2 once and read live telemetry."""
    with_battery = connection.include_battery if include_battery is None else include_battery
    conn = http.client.HTTPConnection(connection.host, connection.port, timeout=connection.timeout)
    try:
        return read_sonnen_snapshot(conn, connection.auth_token, include_battery=with_battery)
    finally:
        conn.close()


@dataclass(frozen=True, slots=True)
class SonnenAdapter:
    """DeviceAdapter reading SonnenBatterie telemetry over persistent HTTP keep-alive."""

    device_id: str
    label: str
    connection: SonnenConfig
    kind: str = "battery"

    @contextmanager
    def connect(self) -> Iterator[PollSession]:
        """Open HTTP keep-alive connection and close it cleanly on exit."""
        conn = http.client.HTTPConnection(
            self.connection.host, self.connection.port, timeout=self.connection.timeout
        )
        try:
            yield CallbackSession(
                lambda: read_sonnen_snapshot(
                    conn,
                    self.connection.auth_token,
                    include_battery=self.connection.include_battery,
                )
            )
        finally:
            conn.close()
