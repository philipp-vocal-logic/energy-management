"""Adapter factory converting validated device configurations into DeviceAdapter instances."""

from __future__ import annotations

from collections.abc import Sequence

from energy_monitor.devices.kostal import KostalAdapter, KostalConfig
from energy_monitor.devices.sonnen import SonnenAdapter, SonnenConfig
from energy_monitor.model import DeviceAdapter

DeviceConfig = KostalConfig | SonnenConfig


def build_adapter(device: DeviceConfig) -> DeviceAdapter:
    """Build a concrete DeviceAdapter for a single validated device configuration."""
    if isinstance(device, KostalConfig):
        return KostalAdapter(
            device_id=device.device_id,
            label=device.label,
            connection=device.modbus,
            sunspec=device.sunspec,
        )
    return SonnenAdapter(
        device_id=device.device_id,
        label=device.label,
        connection=device,
    )


def build_adapters(devices: Sequence[DeviceConfig]) -> list[DeviceAdapter]:
    """Build DeviceAdapter instances for all configured devices in order."""
    return [build_adapter(device) for device in devices]
