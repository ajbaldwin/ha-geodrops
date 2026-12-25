"""Test helpers shared across the GeoDrops tests."""

import dataclasses
from datetime import timedelta
import json
from pathlib import Path
from types import MappingProxyType
from unittest.mock import AsyncMock, patch

from aiogeodrops import DeviceReading
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.geodrops import const
from custom_components.geodrops.config_flow import GeoDropsConfigFlow
from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.util import dt as dt_util

# The probes most tests use, in the shape tests describe a probe: its serial,
# GeoDrops device id and name, and optionally "area_id" and "active".
FRONT = {"serial": "AAA111", "device_id": 1001, "name": "Front"}
BACK = {"serial": "BBB222", "device_id": 1002, "name": "Back"}

# The type of a probe's config subentry.
SUBENTRY_TYPE = "probe"


def load_strings():
    """Return the integration's strings.json."""
    path = Path(__file__).parent.parent / "custom_components" / "geodrops"
    return json.loads((path / "strings.json").read_text(encoding="utf-8"))


class FakeGeoDropsClient:
    """Stands in for aiogeodrops.GeoDropsClient (patched in by conftest.py).

    By default every call succeeds with no data. Tests change a method with
    patch_client(), which patches the class, so it applies to clients that
    already exist (e.g. the coordinator's) as well as ones created later.
    """

    created = []  # (project_id, credentials) of every client made
    init_error = None  # raised by the constructor when set

    def __init__(self, session, project_id, credentials):
        if self.init_error is not None:
            raise self.init_error
        type(self).created.append((project_id, credentials))
        self.project_id = project_id
        self.missing_columns = frozenset()

    async def validate_access(self):
        return None

    async def lookup_serial(self, serial, lookback_hours):
        return None

    async def fetch_latest(self, device_ids, lookback_hours):
        return {}

    async def fetch_battery_history(self, device_ids, days):
        return {}


def patch_client(method, **kwargs):
    """Replace one client method with an AsyncMock(**kwargs), e.g. side_effect=error."""
    return patch.object(FakeGeoDropsClient, method, AsyncMock(**kwargs))


def patch_client_init(error):
    """Make creating a client raise `error` (an unusable key)."""
    return patch.object(FakeGeoDropsClient, "init_error", error)


def probe_subentry(probe):
    """Return the subentry that stores `probe`, as MockConfigEntry takes it.

    The name is the subentry's title and the serial its unique id; everything
    else (the GeoDrops device id, the area, the Active flag) is its data.
    """
    data = {k: v for k, v in probe.items() if k not in ("serial", "name")}
    return {
        "subentry_type": SUBENTRY_TYPE,
        "title": probe["name"],
        "unique_id": probe["serial"],
        "data": data,
    }


def probe_entry(*probes, project="p", key='{"type":"x"}', options=None, **kwargs):
    """Return an entry in the current layout: one subentry per probe.

    It is not added to hass. Given no probes it has one, FRONT.
    """
    kwargs.setdefault("version", GeoDropsConfigFlow.VERSION)
    kwargs.setdefault("minor_version", GeoDropsConfigFlow.MINOR_VERSION)
    return MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=project,
        data={const.CONF_PROJECT_ID: project, const.CONF_CREDENTIALS_JSON: key},
        options=options or {},
        subentries_data=[probe_subentry(p) for p in probes or (FRONT,)],
        **kwargs,
    )


def new_subentry(probe):
    """Return a new subentry object that stores `probe`."""
    stored = probe_subentry(probe)
    return ConfigSubentry(
        data=MappingProxyType(stored["data"]),
        subentry_type=stored["subentry_type"],
        title=stored["title"],
        unique_id=stored["unique_id"],
    )


def mock_subentries(*probes):
    """Return `entry.subentries` for a MagicMock entry with these probes."""
    subentries = [new_subentry(probe) for probe in probes]
    return {subentry.subentry_id: subentry for subentry in subentries}


def subentry_of(entry, serial):
    """Return the subentry of the probe with this serial."""
    (subentry,) = [s for s in entry.subentries.values() if s.unique_id == serial]
    return subentry


def serials(entry):
    """Return the serials of the entry's probes, in subentry order."""
    return [s.unique_id for s in entry.subentries.values()]


def probes_and_settings(entry):
    """Return the entry's probes and its Advanced Options, to compare later."""
    return (
        [
            (s.subentry_id, s.subentry_type, s.title, s.unique_id, dict(s.data))
            for s in entry.subentries.values()
        ],
        dict(entry.options),
    )


def probe_device(hass, entry, serial):
    """Return the Home Assistant device of the probe with this serial, or None."""
    found = [
        d
        for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if (const.DOMAIN, serial) in d.identifiers
    ]
    return found[0] if found else None


def fresh_reading(device_id=1001, **changes):
    """Return a healthy reading taken half an hour ago, with `changes` applied."""
    return DeviceReading(
        **{
            "device_id": device_id,
            "sync_delay_hours": 1.0,
            "moisture_index": 2,
            "moisture_pct": 42.0,
            "moisture_d1": 42.0,
            "moisture_d2": 42.0,
            "moisture_d3": 42.0,
            "temp_surface": 20.0,
            "temp_d1": 20.0,
            "temp_d2": 20.0,
            "temp_d3": 20.0,
            "battery_pct": 90.0,
            "sun_7d": 5.0,
            "qcn_d1": 2,
            "qcn_d2": 2,
            "qcn_d3": 2,
            "next_action": frozenset(),
            "read_at": dt_util.utcnow() - timedelta(minutes=30),
            **changes,
        }
    )


def add_probe_devices(hass, entry):
    """Give each configured probe its Home Assistant device, as the platforms do.

    A probe of a version 1 entry (still in the options) gets a device on the
    entry itself, which is where they were before subentries.
    """
    registry = dr.async_get(hass)
    for device in entry.options.get(const.CONF_DEVICES, []):
        registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(const.DOMAIN, device[const.DEV_SERIAL])},
        )
    for subentry in entry.subentries.values():
        registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            config_subentry_id=subentry.subentry_id,
            identifiers={(const.DOMAIN, subentry.unique_id)},
        )


def probe_issue_id(hass, entry, key, serial):
    """Return a probe's repair issue id, which ends in its Home Assistant device id."""
    return f"{key}_{entry.entry_id}_{probe_device(hass, entry, serial).id}"


def restart_issue_registry(hass):
    """Leave the repairs as a restart does.

    Home Assistant stores only the id of a non-persistent issue, and loads it
    inactive (hidden) until its integration creates it again.
    """
    registry = ir.async_get(hass)
    for key, issue in list(registry.issues.items()):
        if not issue.is_persistent:
            registry.issues[key] = dataclasses.replace(
                issue,
                active=False,
                is_fixable=None,
                learn_more_url=None,
                severity=None,
                translation_key=None,
                translation_placeholders=None,
            )


async def submit_key(hass, result, key, project="p"):
    """Submit a pasted key on a credential step, with the project id if asked.

    Only the fields the shown form has are sent, so this doesn't depend on
    which of them a step asks for.
    """
    shown = {str(field) for field in result["data_schema"].schema}
    wanted = {const.CONF_PROJECT_ID: project, const.CONF_CREDENTIALS_JSON: key}
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {k: v for k, v in wanted.items() if k in shown}
    )
