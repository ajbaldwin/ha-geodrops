from dataclasses import replace
from datetime import timedelta
import json

from aiogeodrops import (
    BatteryPoint,
    DeviceReading,
    GeoDropsAccessDeniedError,
    GeoDropsAuthError,
    GeoDropsCredentialsError,
    GeoDropsQueryError,
)
import pytest

from custom_components.geodrops import (
    async_migrate_entry,
    async_remove_config_entry_device,
    async_setup_entry,
    const,
)
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from tests.common import (
    BACK,
    FRONT,
    FakeGeoDropsClient,
    add_probe_devices,
    patch_client,
    patch_client_init,
    probe_device,
    probe_entry,
    probe_issue_id,
    probe_subentry,
    serials,
    subentry_of,
)
from tests.ha import ONE_ENTRY_PER_DEVICE, MockConfigEntry


def _reading(device_id=1001):
    return DeviceReading(
        device_id=device_id,
        sync_delay_hours=1.0,
        moisture_index=2,
        moisture_pct=42.0,
        moisture_d1=42.0,
        moisture_d2=42.0,
        moisture_d3=42.0,
        temp_surface=20.0,
        temp_d1=20.0,
        temp_d2=20.0,
        temp_d3=20.0,
        battery_pct=90.0,
        sun_7d=5.0,
        qcn_d1=2,
        qcn_d2=2,
        qcn_d3=2,
        battery_mv=5300.0,
        rssi_dbm=-97.0,
        battery_poor=False,
        qcn=2,
        next_action=frozenset({"DW_M_LOW1"}),
    )


def _entry(hass, *probes):
    entry = probe_entry(*probes)
    entry.add_to_hass(hass)
    return entry


def _patch_client(side_effect=None):
    """`side_effect` makes creating the client fail (an unusable stored key)."""
    return patch_client_init(side_effect)


def _patch_fetch(**kw):
    kw.setdefault("return_value", {1001: _reading()})
    return patch_client("fetch_latest", **kw)


def _reauth_flows(hass):
    return [
        f
        for f in hass.config_entries.flow.async_progress_by_handler(const.DOMAIN)
        if f["context"]["source"] == SOURCE_REAUTH
    ]


async def test_setup_creates_28_entities_then_unloads(hass):
    entry = _entry(hass)
    with _patch_client(), _patch_fetch() as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert FakeGeoDropsClient.created == [("p", '{"type":"x"}')]
    fetch.assert_awaited_once_with([1001], const.DEFAULT_LOOKBACK_HOURS)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert len(entities) == 28
    assert hass.states.get("sensor.front_dominant_moisture").state == "42.0"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_entity_ids_names_and_states(hass):
    # translated names must produce the same entity ids as the old hard-coded ones
    # (except renamed sensors such as Battery Status, Reading Quality and Probe
    # Health; existing entities keep their ids)
    entry = _entry(hass)
    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    entity_ids = {
        e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert entity_ids == {
        f"binary_sensor.front_{s}"
        for s in (
            "battery_status",
            "max_moisture_calibration",
            "max_moisture_recalibration",
            "hardware_status",
        )
    } | {
        f"sensor.front_{s}"
        for s in (
            "dominant_moisture",
            "moisture_state",
            "moisture_depth_1",
            "moisture_depth_2",
            "moisture_depth_3",
            "reading_quality_depth_1",
            "reading_quality_depth_2",
            "reading_quality_depth_3",
            "reading_quality",
            "probe_health",
            "next_action_codes",
            "battery",
            "battery_voltage",
            "signal_strength",
            "cloud_upload_delay",
            "surface_temperature",
            "temperature_depth_1",
            "temperature_depth_2",
            "temperature_depth_3",
            "avg_7_day_sun",
            "last_reading",
            "last_detected_watering",
            "watering_confidence",
        )
    } | {"switch.front_active"}
    quality = hass.states.get("sensor.front_reading_quality_depth_2")
    assert quality.attributes["friendly_name"] == "Front Reading Quality Depth 2"
    assert quality.state == "good"
    assert quality.attributes["options"] == ["bad", "poor", "good", "training"]
    assert hass.states.get("sensor.front_moisture_state").state == "moist"
    assert (
        hass.states.get("sensor.front_avg_7_day_sun").attributes["friendly_name"]
        == "Front Avg. 7-Day Sun"
    )
    assert hass.states.get("sensor.front_probe_health").state == "ok"
    assert hass.states.get("sensor.front_next_action_codes").state == "DW_M_LOW1"
    assert hass.states.get("sensor.front_reading_quality").state == "good"
    battery = hass.states.get("binary_sensor.front_battery_status")
    assert battery.attributes["friendly_name"] == "Front Battery Status"
    # No battery history yet, and the latest voltage is above the floor.
    assert battery.state == "unknown"


async def test_options_change_reloads_entry_once(hass):
    entry = _entry(hass)
    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert len(FakeGeoDropsClient.created) == 1
        # Subentries spec criterion 8: Configure opens Advanced Options
        # directly, and saving reloads once.
        result = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                const.CONF_SCAN_INTERVAL: 30,
                const.CONF_LOOKBACK_HOURS: 12,
                const.CONF_WARN_HOURS: 6,
                const.CONF_SKIP_HOURS: 12,
                const.CONF_EXPIRE_MINUTES: 80,
            },
        )
        await hass.async_block_till_done()
    assert len(FakeGeoDropsClient.created) == 2  # reloaded exactly once
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.update_interval.total_seconds() == 30 * 60


async def test_reauth_reloads_entry_once(hass):
    # The entry's update listener reloads it on the key change; the flow must
    # not reload it a second time (two reloads, two BigQuery queries).
    entry = _entry(hass)
    with _patch_client(), _patch_fetch() as fetch:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        result = await entry.start_reauth_flow(hass)
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {const.CONF_CREDENTIALS_JSON: '{"type":"new"}'}
        )
        await hass.async_block_till_done()
    # setup, the reauth form's key check, then the one reload
    assert [c[1] for c in FakeGeoDropsClient.created] == [
        '{"type":"x"}',
        '{"type":"new"}',
        '{"type":"new"}',
    ]
    assert fetch.await_count == 2
    assert entry.state is ConfigEntryState.LOADED


async def test_unparseable_stored_key_starts_reauth(hass):
    entry = _entry(hass)
    with _patch_client(side_effect=GeoDropsCredentialsError("bad json")):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(_reauth_flows(hass)) == 1


async def test_rejected_key_on_first_refresh_starts_reauth(hass):
    entry = _entry(hass)
    with _patch_client(), _patch_fetch(side_effect=GeoDropsAuthError("invalid_grant")):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(_reauth_flows(hass)) == 1


async def test_query_error_on_first_refresh_retries_without_reauth(hass):
    entry = _entry(hass)
    with (
        _patch_client(),
        _patch_fetch(side_effect=GeoDropsQueryError("403 access denied")),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _reauth_flows(hass) == []


async def test_key_rejected_after_setup_starts_reauth(hass):
    entry = _entry(hass)
    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = entry.runtime_data
    with _patch_fetch(side_effect=GeoDropsAuthError("invalid_grant")):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert not coordinator.last_update_success
    assert len(_reauth_flows(hass)) == 1


async def test_diagnostic_and_disabled_sensors(hass):
    entry = _entry(hass)
    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    registry = er.async_get(hass)
    entries = {
        e.unique_id.removeprefix("AAA111_"): e
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    diagnostic = {
        k for k, e in entries.items() if e.entity_category is EntityCategory.DIAGNOSTIC
    }
    assert diagnostic == {
        "battery",
        "battery_poor",
        "battery_voltage",
        "signal_strength",
        "sync_delay",
        "last_reading",
        "qcn_d1",
        "qcn_d2",
        "qcn_d3",
        "qcn",
        "status",
        "next_action",
        "max_moisture_required",
        "wick_renewal",
        "hardware_problem",
        "watering_confidence",
    }
    disabled = {
        k
        for k, e in entries.items()
        if e.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    }
    assert disabled == {
        "sync_delay",
        "sun_7d",
        "battery_voltage",
        "signal_strength",
        "next_action",
        "wick_renewal",
        "hardware_problem",
    }
    assert hass.states.get("sensor.front_cloud_upload_delay") is None
    assert hass.states.get("binary_sensor.front_max_moisture_recalibration") is None
    assert hass.states.get("sensor.front_avg_7_day_sun") is None
    assert (
        hass.states.get("binary_sensor.front_max_moisture_calibration").state == "off"
    )
    # other integrations read the quality states, so they must exist
    assert hass.states.get("sensor.front_reading_quality_depth_1").state == "good"
    assert hass.states.get("sensor.front_dominant_moisture").state == "42.0"


async def test_battery_status_and_repair_from_the_battery_trend(hass):
    entry = _entry(hass)
    now = dt_util.utcnow()
    collapsed = [5300 - 4 * d for d in range(11)] + [5000, 4700, 4500]
    history = {
        1001: [
            BatteryPoint(now - timedelta(days=13 - d), mv)
            for d, mv in enumerate(collapsed)
        ]
    }
    with (
        _patch_client(),
        _patch_fetch(),
        patch_client("fetch_battery_history", return_value=history),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    state = hass.states.get("binary_sensor.front_battery_status")
    assert state.state == "on"
    assert state.attributes["device_class"] == "battery"
    assert ir.async_get(hass).async_get_issue(
        const.DOMAIN, probe_issue_id(hass, entry, "battery_replace", "AAA111")
    )


async def test_upgrade_enables_battery_status_unless_the_user_disabled_it(hass):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id="p",
        version=1,
        minor_version=1,
        data={const.CONF_PROJECT_ID: "p", const.CONF_CREDENTIALS_JSON: '{"type":"x"}'},
        options={
            const.CONF_DEVICES: [
                {"serial": "AAA111", "device_id": 1001, "name": "Front"},
                {"serial": "BBB222", "device_id": 1002, "name": "Back"},
            ]
        },
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)

    def _old_entity(unique_id, disabled_by):
        return registry.async_get_or_create(
            "binary_sensor",
            const.DOMAIN,
            unique_id,
            config_entry=entry,
            disabled_by=disabled_by,
        ).entity_id

    ours = _old_entity("AAA111_battery_poor", er.RegistryEntryDisabler.INTEGRATION)
    users = _old_entity("BBB222_battery_poor", er.RegistryEntryDisabler.USER)
    other = _old_entity("AAA111_wick_renewal", er.RegistryEntryDisabler.INTEGRATION)

    with _patch_client(), _patch_fetch():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert registry.async_get(ours).disabled_by is None
    assert registry.async_get(users).disabled_by is er.RegistryEntryDisabler.USER
    assert registry.async_get(other).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    # Subentries spec criterion 10: the earlier steps, then the subentries.
    assert (entry.version, entry.minor_version) == (2, 3)
    assert serials(entry) == ["AAA111", "BBB222"]


def _old_entry(hass):
    """An entry from before per-probe repair ids ended in the device id."""
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id="p",
        version=1,
        minor_version=2,
        data={const.CONF_PROJECT_ID: "p", const.CONF_CREDENTIALS_JSON: '{"type":"x"}'},
        options={
            const.CONF_DEVICES: [
                {"serial": "AAA111", "device_id": 1001, "name": "Front"}
            ]
        },
    )
    entry.add_to_hass(hass)
    return entry


def _old_issue(hass, issue_id, key, *, is_persistent=False):
    ir.async_create_issue(
        hass,
        const.DOMAIN,
        issue_id,
        is_fixable=False,
        is_persistent=is_persistent,
        severity=ir.IssueSeverity.WARNING,
        translation_key=key,
        translation_placeholders={"name": "Front", "serial": "AAA111", "hours": "24"},
    )


async def test_upgrade_moves_an_offline_repair_to_its_new_id(hass):
    # Spec criterion 4. The probe is silent past the lookback, so no poll
    # would raise the repair again: the upgrade has to carry it over.
    entry = _old_entry(hass)
    add_probe_devices(hass, entry)
    eid = entry.entry_id
    _old_issue(hass, f"probe_offline_{eid}_AAA111", "probe_offline", is_persistent=True)
    ir.async_ignore_issue(hass, const.DOMAIN, f"probe_offline_{eid}_AAA111", True)
    _old_issue(hass, f"battery_replace_{eid}_AAA111", "battery_replace")
    _old_issue(hass, f"max_moisture_required_{eid}_AAA111", "max_moisture_required")

    with _patch_client(), _patch_fetch(return_value={}):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # Subentries spec criterion 10: on to the current version in the same start.
    assert (entry.version, entry.minor_version) == (2, 3)
    new_id = probe_issue_id(hass, entry, "probe_offline", "AAA111")
    assert _issues(hass) == [(const.DOMAIN, new_id)]
    issue = ir.async_get(hass).async_get_issue(const.DOMAIN, new_id)
    assert issue.active
    assert not issue.is_persistent
    assert issue.dismissed_version is not None  # still ignored
    assert issue.translation_key == "probe_offline"
    assert issue.translation_placeholders == {
        "name": "Front",
        "serial": "AAA111",
        "hours": "24",
    }


async def test_upgrade_keeps_an_offline_repair_unignored(hass):
    # Spec criterion 4: only an ignored repair stays ignored.
    entry = _old_entry(hass)
    add_probe_devices(hass, entry)
    old_id = f"probe_offline_{entry.entry_id}_AAA111"
    _old_issue(hass, old_id, "probe_offline", is_persistent=True)

    with _patch_client(), _patch_fetch(return_value={}):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    new_id = probe_issue_id(hass, entry, "probe_offline", "AAA111")
    assert _issues(hass) == [(const.DOMAIN, new_id)]
    issue = ir.async_get(hass).async_get_issue(const.DOMAIN, new_id)
    assert issue.dismissed_version is None


async def test_upgrade_drops_the_old_repair_of_a_probe_without_a_device(hass):
    # Spec criterion 4, edge: with no Home Assistant device there is no new id.
    entry = _old_entry(hass)
    old_id = f"probe_offline_{entry.entry_id}_AAA111"
    _old_issue(hass, old_id, "probe_offline", is_persistent=True)

    with _patch_client(), _patch_fetch(return_value={}):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert _issues(hass) == []
    assert (entry.version, entry.minor_version) == (2, 3)


async def test_new_probe_gets_its_repairs_during_setup(hass):
    # Spec criterion 5. The probe's device doesn't exist at the first poll;
    # the repair must not wait for the second.
    entry = _entry(hass)
    assert dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id) == []
    await _setup_with(hass, entry, {1001: _max_moisture_reading()})
    assert _issues(hass) == [
        (const.DOMAIN, probe_issue_id(hass, entry, "max_moisture_required", "AAA111"))
    ]


async def test_entry_from_a_newer_version_is_not_loaded(hass):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id="p",
        version=3,
        data={const.CONF_PROJECT_ID: "p", const.CONF_CREDENTIALS_JSON: '{"type":"x"}'},
    )
    entry.add_to_hass(hass)
    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR


async def test_migration_refuses_an_entry_from_a_newer_version(hass):
    # Subentries spec, phase 1. Older Home Assistant releases (2026.3) don't
    # refuse such an entry themselves: they ask the integration, which must say
    # no rather than load a layout it can't read. So this calls the migration
    # directly; the test above passes on the pinned release either way.
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id="p",
        version=3,
        data={const.CONF_PROJECT_ID: "p", const.CONF_CREDENTIALS_JSON: '{"type":"x"}'},
        options={},
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry) is False
    # Refused before any of the older migration steps ran.
    assert (entry.version, entry.minor_version) == (3, 1)


def _issues(hass):
    return [key for key in ir.async_get(hass).issues if key[0] == const.DOMAIN]


async def test_access_denied_raises_a_repair_issue_until_a_query_succeeds(hass):
    entry = _entry(hass)
    with (
        _patch_client(),
        _patch_fetch(side_effect=GeoDropsAccessDeniedError("403 Access Denied")),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY  # keeps retrying, no reauth
    assert _reauth_flows(hass) == []
    issue = ir.async_get(hass).async_get_issue(
        const.DOMAIN, f"access_denied_{entry.entry_id}"
    )
    assert issue.translation_key == "access_denied"
    assert issue.translation_placeholders == {
        "project_id": "p",
        "error": "403 Access Denied",
    }
    assert not issue.is_fixable

    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert _issues(hass) == []


async def test_other_query_errors_raise_no_repair_issue(hass):
    entry = _entry(hass)
    with _patch_client(), _patch_fetch(side_effect=GeoDropsQueryError("503")):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _issues(hass) == []


async def test_removing_the_entry_removes_its_repair_issue(hass):
    entry = _entry(hass)
    with _patch_client(), _patch_fetch(side_effect=GeoDropsAccessDeniedError("403")):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert len(_issues(hass)) == 1
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert _issues(hass) == []


def _max_moisture_reading(device_id=1001):
    return replace(_reading(device_id), next_action=frozenset({"ATT_DW_NEW"}))


async def _setup_with(hass, entry, readings):
    with _patch_client(), _patch_fetch(return_value=readings):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


async def _poll(entry, readings):
    with _patch_fetch(return_value=readings):
        await entry.runtime_data.async_refresh()


async def test_max_moisture_code_raises_a_repair_until_it_clears(hass):
    entry = _entry(hass)
    await _setup_with(hass, entry, {1001: _max_moisture_reading()})
    issue = ir.async_get(hass).async_get_issue(
        const.DOMAIN, probe_issue_id(hass, entry, "max_moisture_required", "AAA111")
    )
    assert issue.translation_key == "max_moisture_required"
    assert issue.translation_placeholders == {"name": "Front", "serial": "AAA111"}
    assert issue.severity is ir.IssueSeverity.WARNING
    assert not issue.is_fixable

    await _poll(entry, {1001: _reading()})
    assert _issues(hass) == []


async def test_expired_calibration_raises_its_own_repair(hass):
    entry = _entry(hass)
    reading = replace(_reading(), next_action=frozenset({"DW_RENEW", "DW_M_LOW1"}))
    await _setup_with(hass, entry, {1001: reading})
    assert _issues(hass) == [
        (
            const.DOMAIN,
            probe_issue_id(hass, entry, "max_moisture_recalibration", "AAA111"),
        )
    ]
    issue = ir.async_get(hass).async_get_issue(*_issues(hass)[0])
    assert issue.translation_key == "max_moisture_recalibration"
    assert issue.translation_placeholders == {"name": "Front", "serial": "AAA111"}

    await _poll(entry, {1001: _reading()})
    assert _issues(hass) == []


async def test_max_moisture_repair_survives_a_poll_without_the_probe(hass):
    entry = _entry(hass)
    await _setup_with(hass, entry, {1001: _max_moisture_reading()})
    await _poll(entry, {})  # GeoDrops' table is briefly empty
    assert len(_issues(hass)) == 1
    await _poll(entry, {1001: replace(_reading(), next_action=None)})
    assert len(_issues(hass)) == 1  # no nextAction column: unknown, not fixed


async def test_no_repair_without_the_max_moisture_code(hass):
    entry = _entry(hass)
    await _setup_with(hass, entry, {1001: _reading()})
    assert _issues(hass) == []


async def test_removed_probe_takes_its_max_moisture_repair(hass):
    entry = _entry(hass)
    await _setup_with(hass, entry, {1001: _max_moisture_reading()})
    assert len(_issues(hass)) == 1
    with _patch_client(), _patch_fetch(return_value={}):
        hass.config_entries.async_remove_subentry(
            entry, subentry_of(entry, "AAA111").subentry_id
        )
        await hass.async_block_till_done()
    assert _issues(hass) == []


async def test_removing_the_entry_removes_its_max_moisture_repairs(hass):
    entry = _entry(hass)
    await _setup_with(hass, entry, {1001: _max_moisture_reading()})
    assert len(_issues(hass)) == 1
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert _issues(hass) == []


async def test_errors_are_translated(hass):
    entry = _entry(hass)
    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = entry.runtime_data
    for exc, key in (
        (GeoDropsQueryError("503"), "query_failed"),
        (GeoDropsAccessDeniedError("403"), "access_denied"),
        (GeoDropsAuthError("invalid_grant"), "auth_failed"),
    ):
        with _patch_fetch(side_effect=exc):
            await coordinator.async_refresh()
        err = coordinator.last_exception
        assert (err.translation_domain, err.translation_key) == (const.DOMAIN, key)
        assert err.translation_placeholders == {"error": str(exc)}


async def test_errors_hide_the_gcp_account_from_the_log(hass, caplog):
    # Home Assistant logs these errors, and logs get pasted into public issues.
    entry = _entry(hass)
    key = json.dumps(
        {
            "type": "x",
            "client_email": "ha@key-project.iam.gserviceaccount.com",
            "project_id": "key-project",
        }
    )
    hass.config_entries.async_update_entry(
        entry,
        data={const.CONF_PROJECT_ID: "my-project", const.CONF_CREDENTIALS_JSON: key},
    )
    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = entry.runtime_data
    error = (
        "403 Access Denied: ha@key-project.iam.gserviceaccount.com cannot "
        "use key-project in my-project"
    )
    redacted = "403 Access Denied: **REDACTED** cannot use **REDACTED** in **REDACTED**"
    for exc_type in (GeoDropsQueryError, GeoDropsAccessDeniedError, GeoDropsAuthError):
        with _patch_fetch(side_effect=exc_type(error)):
            await coordinator.async_refresh()
            await hass.async_block_till_done()
        placeholders = coordinator.last_exception.translation_placeholders
        assert placeholders == {"error": redacted}
    assert redacted in caplog.text
    assert "key-project" not in caplog.text
    assert "my-project" not in caplog.text
    # The repair stays in the user's own UI and names the project anyway, so it
    # keeps Google's full text.
    (issue_key,) = _issues(hass)
    issue = ir.async_get(hass).issues[issue_key]
    assert issue.translation_placeholders["error"] == error


async def test_unparseable_key_error_is_translated(hass):
    entry = _entry(hass)
    with (
        _patch_client(side_effect=GeoDropsCredentialsError("bad json")),
        pytest.raises(ConfigEntryAuthFailed) as info,
    ):
        await async_setup_entry(hass, entry)
    assert info.value.translation_key == "invalid_credentials"


async def test_deleting_a_probe_from_its_device_page(hass):
    # Subentries spec criterion 6: Delete on the device page removes the probe
    # as deleting its row does, and it doesn't come back.
    entry = _entry(hass, FRONT, BACK)
    with _patch_client(), _patch_fetch() as fetch:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        device = probe_device(hass, entry, "AAA111")

        assert await async_remove_config_entry_device(hass, entry, device)
        await hass.async_block_till_done()

        assert serials(entry) == ["BBB222"]
        assert probe_device(hass, entry, "AAA111") is None
        assert entry.state is ConfigEntryState.LOADED
        assert entry.runtime_data.device_ids == [1002]  # no longer polled
        fetch.assert_awaited_with([1002], const.DEFAULT_LOOKBACK_HOURS)

        # A restart sets the entry up again from what is stored.
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert probe_device(hass, entry, "AAA111") is None
    assert hass.states.get("sensor.front_dominant_moisture") is None
    assert hass.states.get("sensor.back_dominant_moisture") is not None


async def test_deleting_an_unknown_device_leaves_probes_alone(hass):
    entry = _entry(hass)
    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        orphan = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, "ZZZ999")}
        )

        assert await async_remove_config_entry_device(hass, entry, orphan)
        await hass.async_block_till_done()
    assert serials(entry) == ["AAA111"]
    assert len(FakeGeoDropsClient.created) == 1  # nothing changed: no reload


async def test_deleting_a_probe_through_home_assistants_device_page_command(
    hass, hass_ws_client
):
    # Subentries spec criterion 6, as the device page does it: Home Assistant
    # asks the integration, then removes the device itself if it is still
    # there. The probe's subentry removal has already taken it.
    assert await async_setup_component(hass, "config", {})
    entry = _entry(hass, FRONT, BACK)
    with _patch_client(), _patch_fetch() as fetch:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        device = probe_device(hass, entry, "AAA111")
        client = await hass_ws_client(hass)

        command = {"type": "config/device_registry/remove", "device_id": device.id}
        if not ONE_ENTRY_PER_DEVICE:
            command["type"] = "config/device_registry/remove_config_entry"
            command["config_entry_id"] = entry.entry_id
        await client.send_json_auto_id(command)
        response = await client.receive_json()
        await hass.async_block_till_done()

        assert response["success"], response
        assert serials(entry) == ["BBB222"]
        assert dr.async_get(hass).async_get(device.id) is None
        assert entry.state is ConfigEntryState.LOADED
        fetch.assert_awaited_with([1002], const.DEFAULT_LOOKBACK_HOURS)
    assert hass.states.get("sensor.front_dominant_moisture") is None
    assert hass.states.get("sensor.back_dominant_moisture") is not None


async def test_device_page_delete_waits_for_the_upgrade_to_finish(hass):
    # An entry whose upgrade failed part-way still has its probes in the
    # options, which the next start migrates from. Deleting one now would
    # only last until then, so it is refused.
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id="p",
        version=1,
        minor_version=3,
        data={const.CONF_PROJECT_ID: "p", const.CONF_CREDENTIALS_JSON: '{"type":"x"}'},
        options={const.CONF_DEVICES: [dict(FRONT), dict(BACK)]},
        subentries_data=[probe_subentry(FRONT)],
    )
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, "AAA111")}
    )

    assert await async_remove_config_entry_device(hass, entry, device) is False

    assert serials(entry) == ["AAA111"]
    assert len(entry.options[const.CONF_DEVICES]) == 2
    assert dr.async_get(hass).async_get(device.id) is not None


async def test_probe_deleted_while_not_loaded_loses_its_repairs_at_the_next_start(
    hass,
):
    # Nothing reloads an entry that isn't loaded, and the next start may not
    # get as far as a poll: here the stored key has become unusable. The
    # deleted probe's repairs must go all the same.
    entry = _entry(hass, FRONT, BACK)
    readings = {1001: _max_moisture_reading(), 1002: _max_moisture_reading(1002)}
    await _setup_with(hass, entry, readings)
    back_issue = probe_issue_id(hass, entry, "max_moisture_required", "BBB222")
    assert len(_issues(hass)) == 2
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    hass.config_entries.async_remove_subentry(
        entry, subentry_of(entry, "AAA111").subentry_id
    )
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert len(_issues(hass)) == 2  # nothing has run yet

    with _patch_client(side_effect=GeoDropsCredentialsError("bad json")):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert _issues(hass) == [(const.DOMAIN, back_issue)]


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (GeoDropsQueryError("503"), ConfigEntryState.SETUP_RETRY),
        (GeoDropsAuthError("invalid_grant"), ConfigEntryState.SETUP_ERROR),
    ],
)
async def test_failed_setup_leaves_no_update_listener(hass, error, state):
    # The listener is registered before the first poll. If that poll fails it
    # must be gone again: the credential steps reload such an entry themselves,
    # and a second listener would be added by every retry.
    entry = _entry(hass)
    with _patch_client(), _patch_fetch(side_effect=error):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is state
    assert entry.update_listeners == []

    with _patch_client(), _patch_fetch():
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert len(entry.update_listeners) == 1
