"""Constants for the GeoDrops integration."""

from __future__ import annotations

from typing import Final, NotRequired, TypedDict

DOMAIN: Final = "geodrops"

# Keys in entry.data.
CONF_CREDENTIALS_JSON: Final = "credentials_json"
CONF_PROJECT_ID: Final = "project_id"

# The upload field in the credential forms. Its value is an upload id and is
# never stored: the file's contents go in CONF_CREDENTIALS_JSON.
CONF_CREDENTIALS_FILE: Final = "credentials_file"
# The largest key file the forms accept. A real key is under 3 KB.
MAX_KEY_FILE_BYTES: Final = 64 * 1024

# Keys in entry.options.
CONF_ALERT_HOURS: Final = "offline_alert_hours"
CONF_DEVICES: Final = "devices"  # Entry version 1 only: the probes, now subentries.
CONF_EXPIRE_MINUTES: Final = "expire_after_minutes"
CONF_LOOKBACK_HOURS: Final = "lookback_hours"
CONF_SCAN_INTERVAL: Final = "scan_interval_minutes"
CONF_SKIP_HOURS: Final = "staleness_skip_hours"
CONF_WARN_HOURS: Final = "staleness_warn_hours"

# The config entry's (major) version. In version 2 each probe is a config
# subentry; version 1 kept them in the options. An entry still at version 1,
# after a migration that failed, is migrated from the options at the next
# start, so its probes can't be added, renamed or deleted until then.
ENTRY_VERSION: Final = 2

# Each probe is a config subentry of this type. Its title is the probe's name,
# its unique id the serial, and its data holds DEV_ID and, optionally, DEV_AREA
# and DEV_ACTIVE.
SUBENTRY_PROBE: Final = "probe"

# Keys in each DeviceConfig.
DEV_ACTIVE: Final = "active"  # Optional: False when the probe is out of service.
DEV_AREA: Final = "area_id"  # Optional: the HA area chosen when the probe was added.
DEV_ID: Final = "device_id"
DEV_NAME: Final = "name"
DEV_SERIAL: Final = "serial"

# Defaults, carried over from the standalone service.
# 24 h: over 60 days of history, 12 h would also have flagged a gap that
# recovered on its own.
DEFAULT_ALERT_HOURS: Final = 24
DEFAULT_EXPIRE_MINUTES: Final = 80
DEFAULT_LOOKBACK_HOURS: Final = 12
DEFAULT_SCAN_INTERVAL: Final = 20
DEFAULT_SKIP_HOURS: Final = 12
DEFAULT_WARN_HOURS: Final = 12

# The longest lookback the options allow.
MAX_LOOKBACK_HOURS: Final = 168


class DeviceConfig(TypedDict):
    """A probe, as read from its subentry (see coordinator.probes)."""

    serial: str
    device_id: int
    name: str
    area_id: NotRequired[str]
    active: NotRequired[bool]  # Absent means True.
