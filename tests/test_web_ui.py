"""Contract and offline-asset tests for the local modular web dashboard UI."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from starlette.testclient import TestClient
from trace_check import trace

from energy_monitor.api import create_app
from energy_monitor.devices.replay import build_replay_adapters
from energy_monitor.model import CallbackSession, DaemonConfig, PollSession, ReadingValue
from energy_monitor.store import RollingStore
from energy_monitor.ui_build import main as ui_build_main

ASSET_ATTR_PATTERN = re.compile(r"""(?:href|src)=["']([^"']+)["']""")
ES_IMPORT_PATTERN = re.compile(r"""from\s+["']([^"']+)["']""")
EXTERNAL_URL_PATTERN = re.compile(r"https?://", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _CustomDeviceAdapter:
    device_id: str
    kind: str
    label: str

    @contextmanager
    def connect(self) -> Iterator[PollSession]:
        def _read() -> dict[str, ReadingValue]:
            return {"charging_power_w": 7400, "vehicle_connected": "yes"}

        yield CallbackSession(_read)


@trace("REQ-UI")
def test_dashboard_root_and_all_local_modules_resolve_offline() -> None:
    adapters = [*build_replay_adapters(), _CustomDeviceAdapter("wallbox", "charger", "Wallbox")]
    store = RollingStore(adapters, max_samples=60, clock=lambda: 3000.0)
    store.record_snapshot("wallbox", {"charging_power_w": 7400}, timestamp=3000.0)

    app = create_app(
        store=store, daemon_config=DaemonConfig(poll_interval=5.0), clock=lambda: 3000.0
    )
    with TestClient(app) as client:
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "text/html" in root_resp.headers["content-type"]
        html = root_resp.text
        assert 'id="energy-summary"' in html
        assert 'id="history-chart"' in html
        assert 'id="device-grid"' in html
        assert 'id="view-settings"' in html
        assert 'id="rolling-window"' in html
        assert 'id="pause-toggle"' in html
        assert 'id="buffer-max-samples"' in html
        assert 'id="clear-history-btn"' in html
        assert 'id="series-picker"' in html
        assert 'id="device-toggles"' in html
        assert EXTERNAL_URL_PATTERN.search(html) is None

        referenced = ASSET_ATTR_PATTERN.findall(html)
        assert "/vendor/pico.min.css" in referenced
        assert "/vendor/uPlot.iife.min.js" in referenced
        assert "/js/app.js" in referenced

        for asset_path in referenced:
            assert asset_path.startswith("/")
            asset_resp = client.get(asset_path)
            assert asset_resp.status_code == 200, f"missing asset {asset_path}"
            if not asset_path.startswith("/vendor/"):
                assert EXTERNAL_URL_PATTERN.search(asset_resp.text) is None

        js_queue = ["/js/app.js"]
        visited: set[str] = set()
        while js_queue:
            current_js = js_queue.pop()
            if current_js in visited:
                continue
            visited.add(current_js)
            js_resp = client.get(current_js)
            assert js_resp.status_code == 200
            assert EXTERNAL_URL_PATTERN.search(js_resp.text) is None
            for rel_import in ES_IMPORT_PATTERN.findall(js_resp.text):
                assert rel_import.startswith("./")
                resolved = f"/js/{rel_import.removeprefix('./')}"
                js_queue.append(resolved)

        assert visited == {
            "/js/app.js",
            "/js/api.js",
            "/js/components.js",
            "/js/cards.js",
            "/js/chart.js",
            "/js/prefs.js",
        }

        # Verify API routes remain shadowed ahead of StaticFiles mount
        devices_resp = client.get("/api/devices")
        assert devices_resp.status_code == 200
        ids = [entry["id"] for entry in devices_resp.json()["devices"]]
        assert ids == ["kostal", "sonnen", "wallbox"]

        # Verify outage gap-splitting and unavailable-state handlers are served cleanly
        chart_js = client.get("/js/chart.js").text
        assert "export function resolveGapThreshold" in chart_js
        assert "export function buildColumnarMatrix" in chart_js
        assert "setConnectionState(" in chart_js
        assert "trailingTimestamp" in chart_js

        cards_js = client.get("/js/cards.js").text
        assert "daemonOnline" in cards_js
        assert "maskUnavailableReadings" in cards_js

        app_js = client.get("/js/app.js").text
        assert "markDaemonOffline" in app_js


@trace("REQ-UI")
def test_build_ui_dist_from_system_config_strips_secrets_and_bakes_settings(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        "[daemon]\n"
        "poll_interval = 3.0\n"
        "history_max_samples = 240\n"
        "[devices.sonnen]\n"
        'driver = "sonnen"\n'
        'host = "192.0.2.89"\n'
        'auth_token = "SECRET-TOKEN-123"\n'
        "[ui]\n"
        'title = "Home Solar Monitor"\n'
        'api_base_url = "http://192.0.2.10:8080/"\n'
        'base_path = "./"\n'
        "show_summary = false\n"
        "compact_cards = true\n"
        "window_seconds = 1800\n"
        'hidden_devices = ["kostal"]\n'
        'selected_series = ["sonnen.usoc"]\n',
        encoding="utf-8",
    )
    dist_dir = tmp_path / "dist"
    exit_code = ui_build_main(["--config", str(cfg_path), "--output", str(dist_dir)])
    assert exit_code == 0
    assert (dist_dir / "vendor" / "uPlot.iife.min.js").is_file()
    assert (dist_dir / "css" / "dashboard.css").is_file()
    assert (dist_dir / "js" / "app.js").is_file()

    built_html = (dist_dir / "index.html").read_text(encoding="utf-8")
    built_json = (dist_dir / "ui-config.json").read_text(encoding="utf-8")
    assert "SECRET-TOKEN-123" not in built_html
    assert "SECRET-TOKEN-123" not in built_json
    assert "<title>Home Solar Monitor</title>" in built_html
    assert '<h1 class="topbar-title">Home Solar Monitor</h1>' in built_html
    assert 'src="./js/app.js"' in built_html
    assert 'href="./css/dashboard.css"' in built_html
    assert 'value="240"' in built_html
    assert "0 / 240 samples buffered" in built_html

    script_match = re.search(
        r'<script id="ui-config" type="application/json">(.*?)</script>', built_html
    )
    assert script_match is not None
    baked = json.loads(script_match.group(1))
    assert baked == json.loads(built_json)
    assert baked == {
        "title": "Home Solar Monitor",
        "apiBaseUrl": "http://192.0.2.10:8080",
        "basePath": "./",
        "pollInterval": 3.0,
        "historyMaxSamples": 240,
        "requestTimeoutMs": 4000,
        "defaults": {
            "showSummary": False,
            "showChart": True,
            "compactCards": True,
            "windowSeconds": 1800,
            "hiddenDevices": ["kostal"],
            "selectedSeries": ["sonnen.usoc"],
        },
    }


@trace("REQ-UI")
def test_build_ui_dist_supports_ui_only_config_cli_overrides_and_errors(tmp_path: Path) -> None:
    ui_only = tmp_path / "ui.toml"
    ui_only.write_text(
        '[daemon]\npoll_interval = 2.0\n[ui]\ntitle = "Solar <Test>"\nbase_path = "energy"\n',
        encoding="utf-8",
    )
    dist_dir = tmp_path / "dist"
    exit_code = ui_build_main(
        [
            "--config",
            str(ui_only),
            "--output",
            str(dist_dir),
            "--api-base-url",
            "https://monitor.local/api-root/",
        ]
    )
    assert exit_code == 0
    built_html = (dist_dir / "index.html").read_text(encoding="utf-8")
    assert "<title>Solar &lt;Test&gt;</title>" in built_html
    assert "\\u003cTest>" in built_html
    assert 'src="/energy/js/app.js"' in built_html

    bad_cfg = tmp_path / "bad.toml"
    bad_cfg.write_text("[ui]\nunknown_option = true\n", encoding="utf-8")
    assert ui_build_main(["--config", str(bad_cfg), "--output", str(dist_dir)]) == 2
    assert ui_build_main(["--config", str(tmp_path / "missing.toml")]) == 2
