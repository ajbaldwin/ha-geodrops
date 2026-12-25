"""What differs between the Home Assistant versions the tests run on.

CI runs them on the oldest supported version, a pinned recent one and the
newest one (see .github/workflows/ci.yml).
"""

from homeassistant.const import MAJOR_VERSION, MINOR_VERSION

try:
    # Home Assistant's own test package, published since 2026.12.
    from pytest_homeassistant.common import (
        MockConfigEntry,
        async_fire_time_changed,
        mock_restore_cache_with_extra_data,
    )
except ImportError:
    # The community package before it, which stops at 2026.10.
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_time_changed,
        mock_restore_cache_with_extra_data,
    )

__all__ = [
    "DEVICE_NAME_BEFORE_ENTITY_NAME",
    "ONE_ENTRY_PER_DEVICE",
    "MockConfigEntry",
    "async_fire_time_changed",
    "device_links",
    "mock_restore_cache_with_extra_data",
]

# Since 2026.8 a device is on one config entry, and one subentry or none.
# Before that it could be on several at once.
ONE_ENTRY_PER_DEVICE = (MAJOR_VERSION, MINOR_VERSION) >= (2026, 8)

# By 2026.12 the device's name also comes before a name the user gave the entity.
DEVICE_NAME_BEFORE_ENTITY_NAME = (MAJOR_VERSION, MINOR_VERSION) >= (2026, 12)


def device_links(device):
    """Return each (config entry id, subentry id or None) the device is on."""
    if ONE_ENTRY_PER_DEVICE:
        return {(device.config_entry_id, device.config_subentry_id)}
    return {
        (entry_id, subentry_id)
        for entry_id, subentry_ids in device.config_entries_subentries.items()
        for subentry_id in subentry_ids
    }
