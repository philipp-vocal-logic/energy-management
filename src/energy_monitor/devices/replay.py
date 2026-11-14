"""Deterministic replay DeviceAdapters for offline testing and local dashboard demos."""

from __future__ import annotations

import json
import math
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from energy_monitor.model import CallbackSession, DeviceAdapter, PollSession, ReadingValue


@dataclass(slots=True)
class ReplayAdapter:
    """DeviceAdapter cycling deterministically through preloaded telemetry frames."""

    device_id: str
    kind: str
    label: str
    frames: tuple[dict[str, ReadingValue], ...]
    _cursor: int = field(default=0, init=False, repr=False)

    def _next_frame(self) -> dict[str, ReadingValue]:
        if not self.frames:
            return {}
        frame = dict(self.frames[self._cursor % len(self.frames)])
        self._cursor += 1
        return frame

    @contextmanager
    def connect(self) -> Iterator[PollSession]:
        """Yield an in-memory PollSession cycling through frames."""
        yield CallbackSession(self._next_frame)


def _strip_record(raw: Mapping[str, object]) -> dict[str, ReadingValue]:
    cleaned: dict[str, ReadingValue] = {}
    for key, reading in raw.items():
        if key == "timestamp" or isinstance(reading, bool):
            continue
        if isinstance(reading, int | float | str):
            cleaned[key] = reading
    return cleaned


def _load_jsonl_frames(path: Path) -> list[dict[str, ReadingValue]]:
    frames: list[dict[str, ReadingValue]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parsed = json.loads(line)
        if isinstance(parsed, dict):
            frames.append(_strip_record(parsed))
    return frames


def _synthetic_sonnen_frames() -> list[dict[str, ReadingValue]]:
    frames: list[dict[str, ReadingValue]] = []
    for step in range(24):
        wave = math.sin(step * math.pi / 12.0)
        production = round(1400 + 450 * wave)
        consumption = round(680 + 160 * math.cos(step * math.pi / 6.0))
        battery_pac = consumption - production
        frames.append(
            {
                "production_w": production,
                "consumption_w": consumption,
                "pac_total_w": battery_pac,
                "grid_feed_in_w": round(-battery_pac * 0.05),
                "rsoc": 35 + (step % 10),
                "usoc": 28 + (step % 10),
                "full_charge_capacity_wh": 9667,
                "state_bms": "ready",
                "state_inverter": "running",
                "eclipse_status": "0x01 - ONGRID_READY",
                "cycle_count": 439.0,
                "min_cell_voltage": 3.242,
                "max_cell_voltage": 3.254,
                "min_cell_celsius": 20.1,
                "max_cell_celsius": 22.0,
            }
        )
    return frames


def _derive_kostal_frames(
    sonnen_frames: Sequence[Mapping[str, ReadingValue]],
) -> list[dict[str, ReadingValue]]:
    derived: list[dict[str, ReadingValue]] = []
    for index, sample in enumerate(sonnen_frames):
        raw_prod = sample.get("production_w", 1300)
        ac_power = float(raw_prod) if isinstance(raw_prod, int | float) else 1300.0
        dc_power = round(ac_power * 1.035, 2)
        mppt1_w = round(dc_power * 0.46, 2)
        mppt2_w = round(dc_power - mppt1_w, 2)
        derived.append(
            {
                "manufacturer": "KOSTAL",
                "product_name": "PLENTICORE plus 10",
                "serial_number": "93558WFE00053",
                "total_ac_active_power": round(ac_power, 2),
                "total_dc_power": dc_power,
                "grid_frequency": round(50.0 + ((index % 5) - 2) * 0.01, 2),
                "cabinet_celsius": round(39.5 + (index % 4) * 0.2, 2),
                "heatsink_celsius": round(43.0 + (index % 4) * 0.3, 2),
                "operating_state": 4,
                "mppt1_voltage": 422.5,
                "mppt1_current": round(mppt1_w / 422.5, 2),
                "mppt1_power": mppt1_w,
                "mppt2_voltage": 515.0,
                "mppt2_current": round(mppt2_w / 515.0, 2),
                "mppt2_power": mppt2_w,
            }
        )
    return derived


def build_replay_adapters(sonnen_jsonl: Path | None = None) -> list[DeviceAdapter]:
    """Build synchronized KOSTAL and Sonnen ReplayAdapters from JSONL or synthetic curves."""
    sonnen_frames = (
        _load_jsonl_frames(sonnen_jsonl)
        if sonnen_jsonl is not None and sonnen_jsonl.is_file()
        else []
    )
    if not sonnen_frames:
        sonnen_frames = _synthetic_sonnen_frames()
    kostal_frames = _derive_kostal_frames(sonnen_frames)
    return [
        ReplayAdapter(
            device_id="kostal",
            kind="inverter",
            label="KOSTAL Inverter (Replay)",
            frames=tuple(kostal_frames),
        ),
        ReplayAdapter(
            device_id="sonnen",
            kind="battery",
            label="SonnenBatterie (Replay)",
            frames=tuple(sonnen_frames),
        ),
    ]
