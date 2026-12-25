"""Diagnostics for GeoDrops."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict
import re
from typing import Any

from aiogeodrops import DeviceReading

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import const
from .const import DeviceConfig
from .coordinator import GeoDropsConfigEntry
from .redact import REDACTED, redact_account

# The key is a credential; the project id identifies the user's GCP account.
TO_REDACT = {const.CONF_CREDENTIALS_JSON, const.CONF_PROJECT_ID}
# GeoDrops' table is public, so a serial or device id is enough to read a
# probe's data; names and areas describe the user's home.
TO_REDACT_PROBE = {const.DEV_AREA, const.DEV_ID, const.DEV_NAME, const.DEV_SERIAL}
# In a subentry the name is the title and the serial the unique id.
TO_REDACT_SUBENTRY = {*TO_REDACT_PROBE, "title", "unique_id"}


def _redact_probes(text: str, devices: Iterable[DeviceConfig]) -> str:
    """Return `text` with each probe's serial and device id replaced by REDACTED.

    Whole words only, so a longer number that contains a device id is kept.
    """
    for device in devices:
        for identifier in (device[const.DEV_SERIAL], str(device[const.DEV_ID])):
            text = re.sub(rf"\b{re.escape(identifier)}\b", REDACTED, text)
    return text


def _reading_dict(reading: DeviceReading) -> dict[str, Any]:
    """Return a reading as JSON-ready data (Home Assistant can't encode a frozenset)."""
    data = asdict(reading)
    del data["device_id"]
    if reading.next_action is not None:
        data["next_action"] = sorted(reading.next_action)
    return data


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GeoDropsConfigEntry
) -> dict[str, Any]:
    """Return settings, poll status and each probe's last reading."""
    coordinator = entry.runtime_data
    last_exception: str | None = None
    if (err := coordinator.last_exception) is not None:
        last_exception = _redact_probes(
            redact_account(f"{type(err).__name__}: {err}", entry.data),
            coordinator.devices,
        )
    probes: dict[str, dict[str, Any]] = {}
    # Labelled by position, which matches the order of the redacted subentries.
    for number, device in enumerate(coordinator.devices, start=1):
        device_id = device[const.DEV_ID]
        reading = coordinator.reading(device_id)
        seen = coordinator.reading_time(device_id)
        trend = coordinator.battery_trend(device_id)
        probes[f"probe_{number}"] = {
            "last_seen_in_poll": seen.isoformat() if seen else None,
            "reading": _reading_dict(reading) if reading else None,
            "battery": {
                "outlook": coordinator.battery_outlook(device_id),
                "slope_mv_per_day": trend.slope if trend else None,
                "daily_mv": [[day.isoformat(), mv] for day, mv in trend.daily]
                if trend
                else [],
            },
        }
    interval = coordinator.update_interval
    return {
        "entry": {
            "data": async_redact_data(entry.data, TO_REDACT),
            # An older release, loaded against this entry, could have put
            # probes back in the options.
            "options": async_redact_data(entry.options, TO_REDACT_PROBE),
            "subentries": [
                async_redact_data(
                    {
                        "subentry_type": subentry.subentry_type,
                        "title": subentry.title,
                        "unique_id": subentry.unique_id,
                        "data": dict(subentry.data),
                    },
                    TO_REDACT_SUBENTRY,
                )
                for subentry in entry.subentries.values()
            ],
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "last_exception": last_exception,
            "update_interval_seconds": interval.total_seconds() if interval else None,
            # Columns GeoDrops' table lacked at the last check: the readings'
            # fields they feed are None, so their sensors show unknown.
            "missing_columns": sorted(coordinator.client.missing_columns),
        },
        "probes": probes,
    }
