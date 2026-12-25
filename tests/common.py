"""Test helpers shared across the GeoDrops tests."""

import dataclasses
from unittest.mock import AsyncMock, patch

from custom_components.geodrops import const
from homeassistant.helpers import device_registry as dr, issue_registry as ir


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


def add_probe_devices(hass, entry):
    """Give each configured probe its Home Assistant device, as the platforms do."""
    registry = dr.async_get(hass)
    for device in entry.options[const.CONF_DEVICES]:
        registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(const.DOMAIN, device[const.DEV_SERIAL])},
        )


def probe_issue_id(hass, entry, key, serial):
    """Return a probe's repair issue id, which ends in its Home Assistant device id."""
    (device,) = [
        d
        for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if (const.DOMAIN, serial) in d.identifiers
    ]
    return f"{key}_{entry.entry_id}_{device.id}"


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
