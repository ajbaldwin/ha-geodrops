"""Polling coordinator for GeoDrops probe readings."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any, cast

from aiogeodrops import (
    DeviceReading,
    GeoDropsAccessDeniedError,
    GeoDropsAuthError,
    GeoDropsClient,
    GeoDropsError,
)

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import battery, const
from .battery import HISTORY_DAYS, BatteryOutlook, BatteryTrend
from .const import DeviceConfig
from .redact import redact_account
from .transform import (
    MAX_MOISTURE_CODES,
    RECALIBRATION_CODES,
    classify_staleness,
    data_age_hours,
    has_code,
)

_LOGGER = logging.getLogger(__name__)

TROUBLESHOOTING_URL = "https://github.com/ajbaldwin/ha-geodrops#troubleshooting"

# Per-probe repairs: the issue's translation key, and the nextAction codes
# that raise it. Each one's issue id is "<key>_<entry id>_<probe key>"; see
# probe_keys.
PROBE_ISSUES = (
    # Moisture stays unknown until the test is first run.
    ("max_moisture_required", MAX_MOISTURE_CODES),
    # The calibration is 75 days old; moisture keeps reporting, degraded.
    ("max_moisture_recalibration", RECALIBRATION_CODES),
)

# The battery history is fetched twice a day (it only moves slowly), and again
# after an hour if the fetch fails.
BATTERY_REFRESH = timedelta(hours=12)
BATTERY_RETRY = timedelta(hours=1)

type GeoDropsConfigEntry = ConfigEntry[GeoDropsCoordinator]


def probes(entry: GeoDropsConfigEntry) -> dict[str, DeviceConfig]:
    """Return the entry's probes as stored now, by subentry id.

    A probe's name is its subentry's title and its serial the unique id; the
    rest is the subentry's data.
    """
    return {
        subentry_id: cast(
            "DeviceConfig",
            {
                **subentry.data,
                const.DEV_SERIAL: subentry.unique_id,
                const.DEV_NAME: subentry.title,
            },
        )
        for subentry_id, subentry in entry.subentries.items()
    }


def reload_key(entry: GeoDropsConfigEntry) -> tuple[Any, ...]:
    """Return everything stored in the entry that takes a reload to apply.

    That is all of it but the probes' Active flags, which the Active switch
    changes while the entry stays loaded.
    """
    return (
        dict(entry.data),
        dict(entry.options),
        {
            subentry_id: (
                subentry.title,
                subentry.unique_id,
                {k: v for k, v in subentry.data.items() if k != const.DEV_ACTIVE},
            )
            for subentry_id, subentry in entry.subentries.items()
        },
    )


def device_active(device: DeviceConfig) -> bool:
    """Return whether the user has the probe in service (the default)."""
    return device.get(const.DEV_ACTIVE, True)


def _newer(
    polled: DeviceReading | None, held: DeviceReading | None
) -> DeviceReading | None:
    """Return the newer reading; a table reload can serve an older row."""
    if polled is None or held is None:
        return polled or held
    if (
        polled.read_at is not None
        and held.read_at is not None
        and polled.read_at < held.read_at
    ):
        return held
    return polled


# Raised when a probe's latest reading is older than "Offline alert after",
# or, when every probe is, once for the whole entry.
PROBE_OFFLINE = "probe_offline"
DATA_DELAYED = "data_delayed"
# Raised when a probe's battery voltage says it is about to run out.
BATTERY_REPLACE = "battery_replace"


def data_delayed_issue_id(entry_id: str) -> str:
    """Return the id of the entry's "GeoDrops data delayed" repair issue."""
    return f"{DATA_DELAYED}_{entry_id}"


def probe_keys(hass: HomeAssistant, entry_id: str) -> dict[str, str]:
    """Return each probe's key for its repair issue ids, by serial.

    The key is the id of the probe's Home Assistant device, not its serial:
    Home Assistant puts issue ids in diagnostics downloads, and a serial is
    enough to read a probe's data from GeoDrops' public table. A probe has no
    key until its entities have been added.
    """
    return {
        serial: device.id
        for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry_id)
        for domain, serial in device.identifiers
        if domain == const.DOMAIN
    }


def offline_issue_id(entry_id: str, key: str) -> str:
    """Return the id of a probe's offline repair issue."""
    return f"{PROBE_OFFLINE}_{entry_id}_{key}"


def battery_issue_id(entry_id: str, key: str) -> str:
    """Return the id of a probe's "replace the batteries" repair issue."""
    return f"{BATTERY_REPLACE}_{entry_id}_{key}"


def access_denied_issue_id(entry_id: str) -> str:
    """Return the id of the entry's "access denied" repair issue."""
    return f"access_denied_{entry_id}"


def probe_issue_prefixes(entry_id: str) -> tuple[str, ...]:
    """Return the id prefixes of the entry's per-probe repair issues."""
    return tuple(f"{key}_{entry_id}_" for key, _ in PROBE_ISSUES)


def create_offline_issue(
    hass: HomeAssistant, entry_id: str, key: str, device: DeviceConfig, hours: int
) -> None:
    """Raise a probe's offline repair, or show it again after a restart.

    It is not persistent: Home Assistant would store its placeholders, the
    probe's name and serial, and put them in diagnostics downloads. Only the
    issue's id is kept across a restart, which _sync_offline_issues acts on.
    """
    ir.async_create_issue(
        hass,
        const.DOMAIN,
        offline_issue_id(entry_id, key),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=PROBE_OFFLINE,
        translation_placeholders={
            "name": device[const.DEV_NAME],
            "serial": device[const.DEV_SERIAL],
            "hours": str(hours),
        },
        learn_more_url=TROUBLESHOOTING_URL,
    )


def migrate_issue_ids(hass: HomeAssistant, entry: GeoDropsConfigEntry) -> None:
    """Move the entry's per-probe repairs off ids that ended in the serial.

    Only an offline repair is carried over, ignored if it was: a probe silent
    for longer than the lookback returns no row, so no poll would raise it
    again. The others are raised again by the next poll if they are still due.
    """
    registry = ir.async_get(hass)
    entry_id = entry.entry_id
    keys = probe_keys(hass, entry_id)
    hours: int = entry.options.get(const.CONF_ALERT_HOURS, const.DEFAULT_ALERT_HOURS)
    devices: list[DeviceConfig] = entry.options.get(const.CONF_DEVICES, [])
    for device in devices:
        serial = device[const.DEV_SERIAL]
        old = registry.async_get_issue(const.DOMAIN, offline_issue_id(entry_id, serial))
        if old is not None and (key := keys.get(serial)) is not None:
            create_offline_issue(hass, entry_id, key, device, hours)
            if old.dismissed_version is not None:
                ir.async_ignore_issue(
                    hass, const.DOMAIN, offline_issue_id(entry_id, key), True
                )
        for old_id in (
            offline_issue_id(entry_id, serial),
            battery_issue_id(entry_id, serial),
            *(f"{prefix}{serial}" for prefix in probe_issue_prefixes(entry_id)),
        ):
            ir.async_delete_issue(hass, const.DOMAIN, old_id)


def _all_probe_issue_prefixes(entry_id: str) -> tuple[str, ...]:
    """Return the id prefixes of every kind of per-probe repair issue."""
    return (
        *probe_issue_prefixes(entry_id),
        offline_issue_id(entry_id, ""),
        battery_issue_id(entry_id, ""),
    )


def delete_entry_issues(hass: HomeAssistant, entry_id: str) -> None:
    """Remove every repair issue the entry raised."""
    ir.async_delete_issue(hass, const.DOMAIN, access_denied_issue_id(entry_id))
    ir.async_delete_issue(hass, const.DOMAIN, data_delayed_issue_id(entry_id))
    prefixes = _all_probe_issue_prefixes(entry_id)
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == const.DOMAIN and issue_id.startswith(prefixes):
            ir.async_delete_issue(hass, const.DOMAIN, issue_id)


def delete_removed_probe_issues(
    hass: HomeAssistant, entry: GeoDropsConfigEntry
) -> None:
    """Remove the repairs of probes the entry no longer has.

    A poll does this too, but the poll after a probe is deleted can fail.
    """
    entry_id = entry.entry_id
    serials = {device[const.DEV_SERIAL] for device in probes(entry).values()}
    kept = tuple(
        f"_{entry_id}_{key}"
        for serial, key in probe_keys(hass, entry_id).items()
        if serial in serials
    )
    prefixes = _all_probe_issue_prefixes(entry_id)
    for domain, issue_id in list(ir.async_get(hass).issues):
        if (
            domain == const.DOMAIN
            and issue_id.startswith(prefixes)
            and not issue_id.endswith(kept)
        ):
            ir.async_delete_issue(hass, const.DOMAIN, issue_id)


class GeoDropsCoordinator(DataUpdateCoordinator[dict[int, DeviceReading]]):
    """Polls every configured probe's latest reading in one query."""

    config_entry: GeoDropsConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: GeoDropsConfigEntry, client: GeoDropsClient
    ) -> None:
        """Poll with `client` at the entry's interval."""
        self.client = client
        # When each device's row last came back from a poll. A poll can succeed
        # yet return no row for a device (GeoDrops' table is briefly empty twice
        # a day), so availability is judged per device, not per poll.
        self._seen: dict[int, datetime] = {}
        # Probes already logged as stale, so "warn after" logs once per episode.
        self._stale: set[int] = set()
        # Each probe's battery trend, and when the history is next fetched (None:
        # at the next poll). A failed fetch keeps the trends it had.
        self._battery: dict[int, BatteryTrend] = {}
        self._battery_due: datetime | None = None
        # The probes the history was last fetched for: a new one fetches again.
        self._battery_ids: set[int] = set()
        # Each probe's voltage in the reading before its latest one. The floor
        # check needs both below it, so one bad row can't raise a repair.
        self._previous_mv: dict[int, float | None] = {}
        interval: int = entry.options.get(
            const.CONF_SCAN_INTERVAL, const.DEFAULT_SCAN_INTERVAL
        )
        super().__init__(
            hass,
            _LOGGER,
            name="GeoDrops",
            config_entry=entry,
            update_interval=timedelta(minutes=interval),
        )

    @property
    def devices(self) -> list[DeviceConfig]:
        """The entry's probes, read from its subentries each time."""
        return list(probes(self.config_entry).values())

    @property
    def enabled_devices(self) -> list[DeviceConfig]:
        """The configured probes whose device isn't disabled in Home Assistant."""
        disabled = {
            serial
            for device in dr.async_entries_for_config_entry(
                dr.async_get(self.hass), self.config_entry.entry_id
            )
            if device.disabled_by is not None
            for domain, serial in device.identifiers
            if domain == const.DOMAIN
        }
        return [d for d in self.devices if d[const.DEV_SERIAL] not in disabled]

    @property
    def device_ids(self) -> list[int]:
        """GeoDrops device ids of the probes to poll: every enabled one."""
        return [d[const.DEV_ID] for d in self.enabled_devices]

    def is_active(self, serial: str) -> bool:
        """Return whether the probe is in service, per its subentry as stored now."""
        return any(
            device_active(d) for d in self.devices if d[const.DEV_SERIAL] == serial
        )

    @callback
    def set_active(self, serial: str, active: bool) -> None:
        """Take a probe out of service, or put it back, without a reload.

        The flag is stored in the probe's subentry (absent means active), then
        the repairs are re-synced and the entities told at once rather than at
        the next poll. The entry's update listener sees only this flag change
        and leaves the entry loaded.
        """
        entry = self.config_entry
        for subentry in entry.subentries.values():
            if subentry.unique_id == serial:
                data = {k: v for k, v in subentry.data.items() if k != const.DEV_ACTIVE}
                if not active:
                    data[const.DEV_ACTIVE] = False
                self.hass.config_entries.async_update_subentry(
                    entry, subentry, data=data
                )
        self.sync_issues()
        self.async_update_listeners()

    @callback
    def sync_issues(self) -> None:
        """Bring the repairs up to date with the readings held now."""
        self._sync_issues(self.data or {}, dt_util.utcnow(), self.enabled_devices)

    @callback
    def async_device_updated(
        self, event: Event[dr.EventDeviceRegistryUpdatedData]
    ) -> None:
        """Re-sync the repairs at once when one of the probes is disabled or enabled."""
        data = event.data
        if data["action"] != "update" or "disabled_by" not in data["changes"]:
            return
        if any(
            device.id == data["device_id"]
            for device in dr.async_entries_for_config_entry(
                dr.async_get(self.hass), self.config_entry.entry_id
            )
        ):
            self.sync_issues()

    @property
    def lookback_hours(self) -> int:
        """How far back a poll looks for each probe's latest reading."""
        hours: int = self.config_entry.options.get(
            const.CONF_LOOKBACK_HOURS, const.DEFAULT_LOOKBACK_HOURS
        )
        return hours

    def reading(self, device_id: int) -> DeviceReading | None:
        """Return a probe's latest reading, or None if none has arrived yet."""
        return (self.data or {}).get(device_id)

    def battery_trend(self, device_id: int) -> BatteryTrend | None:
        """Return a probe's battery trend, or None until its history has loaded."""
        return self._battery.get(device_id)

    def battery_outlook(self, device_id: int) -> BatteryOutlook | None:
        """Return whether a probe's batteries need replacing, if known."""
        return self._outlook(device_id, self.reading(device_id))

    def _outlook(
        self, device_id: int, reading: DeviceReading | None
    ) -> BatteryOutlook | None:
        """Combine a probe's battery trend with its last two readings."""
        latest = reading.battery_mv if reading else None
        previous = self._previous_mv.get(device_id)
        both = None if latest is None or previous is None else max(latest, previous)
        return battery.battery_outlook(self._battery.get(device_id), both)

    def reading_time(self, device_id: int) -> datetime | None:
        """Return when a poll last returned a row for this probe."""
        return self._seen.get(device_id)

    async def _async_update_data(self) -> dict[int, DeviceReading]:
        # Read once per poll: it scans the device registry.
        enabled = self.enabled_devices
        ids = [d[const.DEV_ID] for d in enabled]
        if not ids:
            self._seen = {}
            self._clear_access_denied()
            self._sync_issues({}, dt_util.utcnow(), enabled)
            return {}
        # Home Assistant logs these errors, and logs get pasted into public
        # issues, so Google's text loses the project and service account. The
        # access-denied repair, shown only in the user's own UI, keeps it.
        try:
            data = await self.client.fetch_latest(ids, self.lookback_hours)
        except GeoDropsAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=const.DOMAIN,
                translation_key="auth_failed",
                translation_placeholders={"error": self._redact(err)},
            ) from err
        except GeoDropsAccessDeniedError as err:
            self._raise_access_denied(err)
            raise UpdateFailed(
                translation_domain=const.DOMAIN,
                translation_key="access_denied",
                translation_placeholders={"error": self._redact(err)},
            ) from err
        except GeoDropsError as err:
            raise UpdateFailed(
                translation_domain=const.DOMAIN,
                translation_key="query_failed",
                translation_placeholders={"error": self._redact(err)},
            ) from err
        self._clear_access_denied()
        now = dt_util.utcnow()
        for device_id in data:
            self._seen[device_id] = now
        # A device missing from this poll keeps its last reading; the sensors'
        # expire window decides when that is too old to show.
        previous = self.data or {}
        merged: dict[int, DeviceReading] = {}
        for device_id in ids:
            held = previous.get(device_id)
            reading = _newer(data.get(device_id), held)
            if reading is not None:
                merged[device_id] = reading
                if held is not None and reading.read_at != held.read_at:
                    self._previous_mv[device_id] = held.battery_mv
        self._seen = {d: t for d, t in self._seen.items() if d in ids}
        self._previous_mv = {d: v for d, v in self._previous_mv.items() if d in ids}
        await self._refresh_battery(ids, now)
        self._sync_issues(merged, now, enabled)
        return merged

    async def _refresh_battery(self, ids: list[int], now: datetime) -> None:
        """Fetch the battery history when it is due.

        It is a second query, and the trend only matters to the battery
        sensor and repair, so a failure must not fail the poll.
        """
        if set(ids) != self._battery_ids:
            # A probe re-enabled in Home Assistant shouldn't wait half a day.
            self._battery_due = None
        if self._battery_due is not None and now < self._battery_due:
            return
        self._battery_ids = set(ids)
        try:
            history = await self.client.fetch_battery_history(ids, HISTORY_DAYS)
        except GeoDropsError as err:
            self._battery_due = now + BATTERY_RETRY
            _LOGGER.debug("Battery history query failed: %s", self._redact(err))
            return
        except (TypeError, ValueError) as err:
            # A row aiogeodrops can't parse (e.g. after GeoDrops changes a
            # column's type) mustn't take the readings down with it.
            self._battery_due = now + BATTERY_RETRY
            _LOGGER.debug("Battery history couldn't be read: %s", err)
            return
        self._battery_due = now + BATTERY_REFRESH
        trends: dict[int, BatteryTrend] = {}
        for device_id in ids:
            trend = battery.battery_trend(history.get(device_id, []))
            held = self._battery.get(device_id)
            # A table reload can serve only older rows: keep what we had.
            if (
                held is not None
                and held.daily
                and (not trend.daily or trend.daily[-1][0] < held.daily[-1][0])
            ):
                trend = held
            trends[device_id] = trend
        self._battery = trends

    def _sync_issues(
        self,
        readings: dict[int, DeviceReading],
        now: datetime,
        enabled: list[DeviceConfig],
    ) -> None:
        """Bring the staleness log and every repair up to date.

        A probe with no key yet (see probe_keys) raises no repair: setup syncs
        again once its entities, and so its device, exist.
        """
        keys = probe_keys(self.hass, self.config_entry.entry_id)
        self._log_staleness(readings, now, enabled)
        self._sync_probe_issues(readings, enabled, keys)
        self._sync_offline_issues(readings, now, enabled, keys)
        self._sync_battery_issues(readings, enabled, keys)

    def _redact(self, err: GeoDropsError) -> str:
        """Strip the user's GCP account from the error, and return its text.

        The error itself is rewritten too: it is chained to the one raised, and
        Home Assistant's debug log prints the whole chain.
        """
        err.args = (redact_account(str(err), self.config_entry.data),)
        return str(err)

    def _raise_access_denied(self, err: GeoDropsAccessDeniedError) -> None:
        """Only a change in GCP fixes a 403, so tell the user in Repairs."""
        ir.async_create_issue(
            self.hass,
            const.DOMAIN,
            access_denied_issue_id(self.config_entry.entry_id),
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="access_denied",
            translation_placeholders={
                "project_id": self.config_entry.data[const.CONF_PROJECT_ID],
                "error": str(err),
            },
            learn_more_url=TROUBLESHOOTING_URL,
        )

    def _clear_access_denied(self) -> None:
        """Remove the repair issue once a poll succeeds."""
        ir.async_delete_issue(
            self.hass, const.DOMAIN, access_denied_issue_id(self.config_entry.entry_id)
        )

    def _sync_probe_issues(
        self,
        readings: dict[int, DeviceReading],
        enabled: list[DeviceConfig],
        keys: dict[str, str],
    ) -> None:
        """Raise a repair for each probe GeoDrops wants max-moisture calibrated.

        Only the user can run the test, in GeoDrops' app, so it is worth a
        repair. Each issue clears once its code goes away. A probe with no
        reading or no nextAction column keeps its issues as they are. An
        inactive or disabled probe has none: they drop with the sweep below.
        """
        entry_id = self.config_entry.entry_id
        wanted: set[str] = set()
        for device in enabled:
            serial = device[const.DEV_SERIAL]
            if not device_active(device) or (key := keys.get(serial)) is None:
                continue
            reading = readings.get(device[const.DEV_ID])
            for translation_key, codes in PROBE_ISSUES:
                issue_id = f"{translation_key}_{entry_id}_{key}"
                wanted.add(issue_id)
                needed = (
                    None if reading is None else has_code(reading.next_action, codes)
                )
                if needed:
                    ir.async_create_issue(
                        self.hass,
                        const.DOMAIN,
                        issue_id,
                        is_fixable=False,
                        severity=ir.IssueSeverity.WARNING,
                        translation_key=translation_key,
                        translation_placeholders={
                            "name": device[const.DEV_NAME],
                            "serial": serial,
                        },
                        learn_more_url=TROUBLESHOOTING_URL,
                    )
                elif needed is False:
                    ir.async_delete_issue(self.hass, const.DOMAIN, issue_id)
        # Probes that were deleted, or are out of service, take their issues
        # with them.
        prefixes = probe_issue_prefixes(entry_id)
        for domain, issue_id in list(ir.async_get(self.hass).issues):
            if (
                domain == const.DOMAIN
                and issue_id.startswith(prefixes)
                and issue_id not in wanted
            ):
                ir.async_delete_issue(self.hass, const.DOMAIN, issue_id)

    def _sync_battery_issues(
        self,
        readings: dict[int, DeviceReading],
        enabled: list[DeviceConfig],
        keys: dict[str, str],
    ) -> None:
        """Raise a repair for each probe whose batteries need replacing now.

        Each clears once the outlook is better. A probe whose outlook is unknown
        (its history hasn't loaded yet) keeps its issue as it is. An inactive or
        disabled probe has none: they drop with the sweep below.
        """
        entry_id = self.config_entry.entry_id
        wanted: set[str] = set()
        for device in enabled:
            serial = device[const.DEV_SERIAL]
            if not device_active(device) or (key := keys.get(serial)) is None:
                continue
            issue_id = battery_issue_id(entry_id, key)
            wanted.add(issue_id)
            # From `readings`, not self.data: that isn't updated until the poll ends.
            outlook = self._outlook(
                device[const.DEV_ID], readings.get(device[const.DEV_ID])
            )
            if outlook == "now":
                ir.async_create_issue(
                    self.hass,
                    const.DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key=BATTERY_REPLACE,
                    translation_placeholders={
                        "name": device[const.DEV_NAME],
                        "serial": serial,
                    },
                    learn_more_url=TROUBLESHOOTING_URL,
                )
            elif outlook is not None:
                ir.async_delete_issue(self.hass, const.DOMAIN, issue_id)
        # Removed, disabled and inactive probes take their issues with them.
        prefix = battery_issue_id(entry_id, "")
        for domain, issue_id in list(ir.async_get(self.hass).issues):
            if (
                domain == const.DOMAIN
                and issue_id.startswith(prefix)
                and issue_id not in wanted
            ):
                ir.async_delete_issue(self.hass, const.DOMAIN, issue_id)

    def _sync_offline_issues(
        self,
        readings: dict[int, DeviceReading],
        now: datetime,
        enabled: list[DeviceConfig],
        keys: dict[str, str],
    ) -> None:
        """Raise a repair for each probe silent past "Offline alert after".

        When two or more probes are silent and none is reporting, the cause is
        GeoDrops' data rather than the probes, so one entry-wide issue replaces
        the per-probe ones. A probe with no reading (after a restart, silent for
        longer than the lookback) keeps the issue it had: Home Assistant kept
        its id, hidden, and this shows it again.

        Inactive and disabled probes raise none and never count as silent. An
        inactive probe that is reporting still shows the data is flowing.
        """
        options = self.config_entry.options
        hours: int = options.get(const.CONF_ALERT_HOURS, const.DEFAULT_ALERT_HOURS)
        entry_id = self.config_entry.entry_id
        active = [d for d in enabled if device_active(d)]
        offline: list[DeviceConfig] = []
        fresh: list[DeviceConfig] = []
        for device in enabled:
            reading = readings.get(device[const.DEV_ID])
            age = None if reading is None else data_age_hours(reading, now)
            if age is None:
                continue
            if age <= hours:
                fresh.append(device)
            elif device_active(device):
                offline.append(device)
        delayed_id = data_delayed_issue_id(entry_id)
        registry = ir.async_get(self.hass)
        if len(active) >= 2 and len(offline) >= 2 and not fresh:
            ir.async_create_issue(
                self.hass,
                const.DOMAIN,
                delayed_id,
                is_fixable=False,
                is_persistent=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=DATA_DELAYED,
                translation_placeholders={"hours": str(hours)},
                learn_more_url=TROUBLESHOOTING_URL,
            )
            wanted: set[str] = set()
        else:
            # Fewer than two probes in service can't be "every probe" silent.
            if fresh or len(active) < 2:
                ir.async_delete_issue(self.hass, const.DOMAIN, delayed_id)
            delayed = registry.async_get_issue(const.DOMAIN, delayed_id) is not None
            # Every probe in service that isn't reporting, by its issue id.
            silent = {
                offline_issue_id(entry_id, key): d
                for d in active
                if d not in fresh and (key := keys.get(d[const.DEV_SERIAL])) is not None
            }
            wanted = set(silent)
            for issue_id, device in [] if delayed else silent.items():
                # With no reading to judge it by, only a probe that had the
                # issue before the restart gets it back.
                if (
                    device in offline
                    or registry.async_get_issue(const.DOMAIN, issue_id) is not None
                ):
                    create_offline_issue(
                        self.hass,
                        entry_id,
                        keys[device[const.DEV_SERIAL]],
                        device,
                        hours,
                    )
        # Reporting, inactive, disabled and removed probes and, under the
        # entry-wide issue, every probe drop their offline issues.
        prefix = offline_issue_id(entry_id, "")
        for domain, issue_id in list(registry.issues):
            if (
                domain == const.DOMAIN
                and issue_id.startswith(prefix)
                and issue_id not in wanted
            ):
                ir.async_delete_issue(self.hass, const.DOMAIN, issue_id)

    def _log_staleness(
        self,
        readings: dict[int, DeviceReading],
        now: datetime,
        enabled: list[DeviceConfig],
    ) -> None:
        """Warn once when a probe's data passes "warn after"; note when it recovers."""
        options = self.config_entry.options
        warn: int = options.get(const.CONF_WARN_HOURS, const.DEFAULT_WARN_HOURS)
        skip: int = options.get(const.CONF_SKIP_HOURS, const.DEFAULT_SKIP_HOURS)
        active = [d for d in enabled if device_active(d)]
        # Out of service ends an episode: back in service, it can warn again.
        self._stale &= {d[const.DEV_ID] for d in active}
        for device in active:
            device_id = device[const.DEV_ID]
            reading = readings.get(device_id)
            age = None if reading is None else data_age_hours(reading, now)
            stale = age is not None and classify_staleness(age, warn, skip) != "ok"
            if stale and device_id not in self._stale:
                self._stale.add(device_id)
                # The name only: logs get pasted into public issues, and a
                # serial is enough to read the probe's data.
                _LOGGER.warning(
                    "Probe %s has not reported for %.1f hours (warn after %s hours)",
                    device[const.DEV_NAME],
                    age,
                    warn,
                )
            elif not stale and device_id in self._stale and age is not None:
                self._stale.discard(device_id)
                _LOGGER.info("Probe %s is reporting again", device[const.DEV_NAME])
