"""The GeoDrops integration."""

from __future__ import annotations

import inspect
from types import MappingProxyType

from aiogeodrops import GeoDropsClient, GeoDropsCredentialsError

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import const
from .const import DeviceConfig
from .coordinator import (
    GeoDropsConfigEntry,
    GeoDropsCoordinator,
    delete_entry_issues,
    delete_removed_probe_issues,
    migrate_issue_ids,
    probes,
    reload_key,
)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: GeoDropsConfigEntry) -> bool:
    """Set up GeoDrops from a config entry."""
    # First, before anything that can fail: a probe deleted while the entry
    # wasn't loaded was not followed by a reload, and neither the stored key
    # nor the first poll has to work for its repairs to go.
    delete_removed_probe_issues(hass, entry)
    try:
        client = GeoDropsClient(
            async_get_clientsession(hass),
            entry.data[const.CONF_PROJECT_ID],
            entry.data[const.CONF_CREDENTIALS_JSON],
        )
    except GeoDropsCredentialsError as err:
        # The stored key can't even be parsed, so retrying won't fix it.
        raise ConfigEntryAuthFailed(
            translation_domain=const.DOMAIN,
            translation_key="invalid_credentials",
            translation_placeholders={"error": str(err)},
        ) from err

    # Normally changes nothing: the migration linked them. It repairs a link
    # lost when Home Assistant stopped between saving the entry and the
    # registries, or while an older release was installed.
    link_probes(hass, entry)

    # Home Assistant doesn't reload an entry whose subentries change, so an
    # update listener does. It makes the one reload for every change, which is
    # why no flow here may use a helper that reloads as well. It listens from
    # here on, before the first poll, so a change made during setup isn't lost.
    loaded = reload_key(entry)

    async def _async_entry_updated(
        hass: HomeAssistant, entry: GeoDropsConfigEntry
    ) -> None:
        """Reload unless all that changed is a probe's Active flag."""
        nonlocal loaded
        if (changed := reload_key(entry)) != loaded:
            loaded = changed
            hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))

    coordinator = GeoDropsCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    entry.async_on_unload(
        hass.bus.async_listen(
            dr.EVENT_DEVICE_REGISTRY_UPDATED, coordinator.async_device_updated
        )
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # A probe's repairs are keyed by its device, which a newly added probe has
    # only now, so the first poll raised none for it.
    coordinator.sync_issues()
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: GeoDropsConfigEntry) -> bool:
    """Migrate an entry from an older version of the integration.

    An entry from a newer major version is refused: its layout is unknown.
    Newer Home Assistant releases refuse it before calling this, but older
    ones the integration still supports leave it to the integration.
    """
    if entry.version > const.ENTRY_VERSION:
        return False
    if entry.version == 1:
        _migrate_version_1(hass, entry)
    return True


def _migrate_version_1(hass: HomeAssistant, entry: GeoDropsConfigEntry) -> None:
    """Bring a version 1 entry up to version 2, a minor version at a time."""
    if entry.minor_version < 2:
        # Battery Status was disabled by default; now it is the battery warning,
        # so turn it on once for existing installs. One the user disabled stays so.
        # Home Assistant reloads the entry about 30 s later to add the entity.
        registry = er.async_get(hass)
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            if (
                entity.unique_id.endswith("_battery_poor")
                and entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            ):
                registry.async_update_entity(entity.entity_id, disabled_by=None)
        hass.config_entries.async_update_entry(entry, minor_version=2)
    if entry.minor_version < 3:
        # Per-probe repair ids ended in the serial, which showed in diagnostics.
        migrate_issue_ids(hass, entry)
        hass.config_entries.async_update_entry(entry, minor_version=3)
    # Version 2: each probe is a subentry rather than an item in the options.
    # The minor version stays 3, so the steps above, which older releases also
    # have, find nothing to do if one is ever loaded against this entry.
    devices: list[DeviceConfig] = entry.options.get(const.CONF_DEVICES, [])
    # A probe has a subentry already if an earlier attempt got that far.
    serials = {subentry.unique_id for subentry in entry.subentries.values()}
    for device in devices:
        serial = device[const.DEV_SERIAL]
        if serial in serials:
            continue
        serials.add(serial)
        hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=MappingProxyType(
                    {
                        key: value
                        for key, value in device.items()
                        if key not in (const.DEV_SERIAL, const.DEV_NAME)
                    }
                ),
                subentry_type=const.SUBENTRY_PROBE,
                title=device[const.DEV_NAME],
                unique_id=serial,
            ),
        )
    link_probes(hass, entry)
    # Last, and in one update: until then a failed migration starts over.
    hass.config_entries.async_update_entry(
        entry,
        options={k: v for k, v in entry.options.items() if k != const.CONF_DEVICES},
        version=2,
    )


def link_probes(hass: HomeAssistant, entry: GeoDropsConfigEntry) -> None:
    """Attach each probe's existing device and entities to its subentry.

    Entities first. When a device moves, Home Assistant deletes the entities
    it leaves behind where it was, which here is on the entry itself.
    """
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    by_serial = {
        serial: device
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id)
        for domain, serial in device.identifiers
        if domain == const.DOMAIN
    }
    for subentry_id, probe in probes(entry).items():
        if (device := by_serial.get(probe[const.DEV_SERIAL])) is None:
            continue
        for entity in er.async_entries_for_device(
            entities, device.id, include_disabled_entities=True
        ):
            if entity.config_entry_id == entry.entry_id:
                entities.async_update_entity(
                    entity.entity_id, config_subentry_id=subentry_id
                )
        _move_device(devices, device.id, entry.entry_id, subentry_id)


def _move_device(
    registry: dr.DeviceRegistry, device_id: str, entry_id: str, subentry_id: str
) -> None:
    """Move a device from the entry itself to one of its subentries."""
    update = registry.async_update_device
    if "new_config_subentry_id" in inspect.signature(update).parameters:
        update(device_id, new_config_subentry_id=subentry_id)
        return
    # Home Assistant before 2026.8, where a device can be on the entry and a
    # subentry at once. Two calls, adding first: one call that does both
    # removes the device.
    update(device_id, add_config_entry_id=entry_id, add_config_subentry_id=subentry_id)
    update(device_id, remove_config_entry_id=entry_id, remove_config_subentry_id=None)


async def async_unload_entry(hass: HomeAssistant, entry: GeoDropsConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: GeoDropsConfigEntry) -> None:
    """Clear the entry's repair issues when the entry is deleted."""
    delete_entry_issues(hass, entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: GeoDropsConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Let the user delete a probe from its device page.

    Probes are only ever added by the user, so there is no way to tell a dead
    probe from a quiet one; removal is theirs to decide. Removing its subentry
    too keeps it from coming back on the next reload.

    Refused while the entry is waiting to be migrated: the probe would come
    back from the options, which the next start migrates from.
    """
    if entry.version < const.ENTRY_VERSION:
        return False
    serials = {
        ident for domain, ident in device_entry.identifiers if domain == const.DOMAIN
    }
    for subentry in list(entry.subentries.values()):
        if subentry.unique_id in serials:
            hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    return True
