"""Tests for RollingStore, resilient PollerGroup, ReplayAdapter, and HTTP API endpoints."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from trace_check import trace

from energy_monitor.api import create_app
from energy_monitor.config import parse_system_config
from energy_monitor.devices import build_adapters
from energy_monitor.devices.replay import ReplayAdapter, build_replay_adapters
from energy_monitor.model import CallbackSession, PollSession, ReadingValue
from energy_monitor.poller import PollerGroup
from energy_monitor.store import RollingStore


@dataclass
class _StubAdapter:
    device_id: str
    kind: str
    label: str
    responses: list[dict[str, ReadingValue] | Exception] = field(default_factory=list)
    cursor: int = 0

    @contextmanager
    def connect(self) -> Iterator[PollSession]:
        def _next_reading() -> dict[str, ReadingValue]:
            if not self.responses:
                return {"power_w": 0}
            outcome = self.responses[min(self.cursor, len(self.responses) - 1)]
            self.cursor += 1
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        yield CallbackSession(_next_reading)


@trace("REQ-STORE")
def test_rolling_store_coalesces_cycles_evicts_fifo_and_filters_since() -> None:
    clock_now = [1000.0]
    inv = _StubAdapter("kostal", "inverter", "KOSTAL")
    bat = _StubAdapter("sonnen", "battery", "Sonnen")
    store = RollingStore([inv, bat], max_samples=3, bucket_seconds=1.0, clock=lambda: clock_now[0])

    initial = store.list_devices()
    assert [dev.device_id for dev in initial] == ["kostal", "sonnen"]
    assert all(dev.status == "offline" and dev.updated_at is None for dev in initial)

    # Same 1s bucket coalesces both online devices into 1 HistorySample
    store.record_snapshot("kostal", {"total_ac_active_power": 1200.5, "manufacturer": "KOSTAL"})
    clock_now[0] = 1000.2
    store.record_snapshot("sonnen", {"usoc": 18, "pac_total_w": -500, "state_bms": "ready"})

    samples = store.query_history()
    assert len(samples) == 1
    assert samples[0].readings == {
        "kostal.total_ac_active_power": 1200.5,
        "sonnen.usoc": 18,
        "sonnen.pac_total_w": -500,
    }

    # Device failure marks kostal offline; subsequent buckets omit kostal numeric keys
    store.record_failure("kostal", "connection timed out")
    devices = {dev.device_id: dev for dev in store.list_devices()}
    assert devices["kostal"].status == "offline"
    assert devices["kostal"].error == "connection timed out"
    assert devices["kostal"].readings["total_ac_active_power"] == 1200.5

    for step in (1005.0, 1010.0, 1015.0):
        clock_now[0] = step
        store.record_snapshot("sonnen", {"usoc": int(step - 990)})

    # max_samples=3 evicted the 1000.2 sample
    bounded = store.query_history()
    assert [sample.timestamp for sample in bounded] == [1005.0, 1010.0, 1015.0]
    assert "kostal.total_ac_active_power" not in bounded[0].readings

    delta = store.query_history(since=1005.0)
    assert [sample.timestamp for sample in delta] == [1010.0, 1015.0]

    with pytest.raises(ValueError, match="max_samples"):
        RollingStore([inv], max_samples=0)
    with pytest.raises(ValueError, match="interval"):
        PollerGroup([inv], store, interval=0)


@trace("REQ-DAEMON")
def test_poller_group_isolates_device_failures_and_recovers() -> None:
    flaky_kostal = _StubAdapter(
        "kostal",
        "inverter",
        "KOSTAL",
        responses=[OSError("broken pipe"), {"total_ac_active_power": 950.0}],
    )
    healthy_sonnen = _StubAdapter(
        "sonnen",
        "battery",
        "Sonnen",
        responses=[{"usoc": 22}, {"usoc": 23}],
    )
    store = RollingStore([flaky_kostal, healthy_sonnen], max_samples=20, bucket_seconds=0.0)

    with PollerGroup([flaky_kostal, healthy_sonnen], store, interval=0.02):
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            by_id = {dev.device_id: dev for dev in store.list_devices()}
            if by_id["kostal"].status == "online" and by_id["sonnen"].status == "online":
                break
            time.sleep(0.01)

    final_by_id = {dev.device_id: dev for dev in store.list_devices()}
    assert final_by_id["kostal"].status == "online"
    assert final_by_id["kostal"].readings["total_ac_active_power"] == 950.0
    assert final_by_id["sonnen"].status == "online"
    assert final_by_id["sonnen"].readings["usoc"] in (22, 23)


@trace("REQ-DAEMON")
def test_http_api_serves_devices_and_history_without_secrets() -> None:
    cfg = parse_system_config(
        "[daemon]\nport = 8090\npoll_interval = 2.0\nhistory_max_samples = 50\n"
        '[devices.sonnen]\ndriver = "sonnen"\nlabel = "Vault Battery"\n'
        'host = "192.0.2.89"\nauth_token = "TOP-SECRET-TOKEN-999"\n'
    )
    adapters = build_adapters(cfg.devices)
    store = RollingStore(adapters, max_samples=cfg.daemon.history_max_samples, clock=lambda: 2000.0)
    store.record_snapshot("sonnen", {"usoc": 44, "pac_total_w": 310}, timestamp=1998.0)

    app = create_app(store=store, daemon_config=cfg.daemon, clock=lambda: 2000.0)
    with TestClient(app) as client:
        dev_resp = client.get("/api/devices")
        assert dev_resp.status_code == 200
        assert "TOP-SECRET-TOKEN-999" not in dev_resp.text
        body = dev_resp.json()
        assert body["poll_interval"] == 2.0
        assert body["devices"][0]["id"] == "sonnen"
        assert body["devices"][0]["status"] == "online"
        assert body["devices"][0]["readings"]["usoc"] == 44

        hist_resp = client.get("/api/history")
        assert hist_resp.status_code == 200
        assert hist_resp.json()["samples"] == [
            {"timestamp": 1998.0, "readings": {"sonnen.usoc": 44, "sonnen.pac_total_w": 310}}
        ]

        empty_delta = client.get("/api/history?since=1998.0")
        assert empty_delta.status_code == 200
        assert empty_delta.json()["samples"] == []

        bad_query = client.get("/api/history?since=not-a-timestamp")
        assert bad_query.status_code == 400


@trace("REQ-REPLAY")
def test_replay_adapters_cycle_jsonl_and_synthetic_telemetry(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "sample_sonnen.jsonl"
    jsonl_path.write_text(
        json.dumps({"timestamp": "2026-10-31T12:00:00Z", "usoc": 31, "production_w": 1400})
        + "\n"
        + json.dumps({"timestamp": "2026-10-31T12:00:05Z", "usoc": 32, "production_w": 1450})
        + "\n",
        encoding="utf-8",
    )
    adapters = build_replay_adapters(jsonl_path)
    assert [adapter.device_id for adapter in adapters] == ["kostal", "sonnen"]

    sonnen_replay = adapters[1]
    assert isinstance(sonnen_replay, ReplayAdapter)
    with sonnen_replay.connect() as session:
        first = session.read_snapshot()
        second = session.read_snapshot()
        third = session.read_snapshot()
    assert "timestamp" not in first
    assert first["usoc"] == 31
    assert second["usoc"] == 32
    assert third["usoc"] == 31


@trace("REQ-DAEMON")
def test_state_endpoint_conditional_polling_and_rolling_log_controls() -> None:
    cfg = parse_system_config(
        "[daemon]\npoll_interval = 5.0\nhistory_max_samples = 60\n"
        '[devices.kostal]\ndriver = "kostal"\nhost = "127.0.0.1"\n'
    )
    adapters = build_adapters(cfg.devices)
    store = RollingStore(
        adapters,
        max_samples=cfg.daemon.history_max_samples,
        bucket_seconds=0.0,
        clock=lambda: 4000.0,
    )
    store.record_snapshot(
        "kostal", {"total_ac_active_power": 1100.0, "unit_id": 71}, timestamp=4000.0
    )

    app = create_app(store=store, daemon_config=cfg.daemon, clock=lambda: 4000.0)
    with TestClient(app) as client:
        first = client.get("/api/state")
        assert first.status_code == 200
        payload = first.json()
        assert payload["unchanged"] is False
        assert payload["history_max_samples"] == 60
        rev1 = payload["revision"]
        assert payload["samples"] == [
            {"timestamp": 4000.0, "readings": {"kostal.total_ac_active_power": 1100.0}}
        ]

        unchanged = client.get(f"/api/state?rev={rev1}&since=4000.0")
        assert unchanged.status_code == 200
        assert unchanged.json() == {
            "unchanged": True,
            "server_timestamp": 4000.0,
            "revision": rev1,
            "history_max_samples": 60,
        }

        store.record_snapshot("kostal", {"total_ac_active_power": 1250.0}, timestamp=4005.0)
        delta = client.get(f"/api/state?rev={rev1}&since=4000.0")
        assert delta.status_code == 200
        delta_json = delta.json()
        assert delta_json["unchanged"] is False
        assert delta_json["revision"] > rev1
        assert delta_json["samples"] == [
            {"timestamp": 4005.0, "readings": {"kostal.total_ac_active_power": 1250.0}}
        ]

        resized = client.post("/api/history/config", json={"max_samples": 120})
        assert resized.status_code == 200
        assert resized.json()["history_max_samples"] == 120
        assert store.max_samples == 120

        assert client.post("/api/history/config", json={"max_samples": 2}).status_code == 400

        cleared = client.post("/api/history/clear")
        assert cleared.status_code == 200
        assert store.query_history() == []
