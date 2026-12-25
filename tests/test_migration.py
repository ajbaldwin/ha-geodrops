"""The upgrade from probes in the options (entry version 1) to subentries.

Each test starts from what an existing install has: the probes in
`options["devices"]`, and their devices and entities in the registries, on the
entry itself rather than on a subentry, with the changes a user makes to them.
"""

from contextlib import contextmanager
from datetime import timedelta
import inspect
from unittest.mock import patch

import pytest

from custom_components.geodrops import async_migrate_entry, const
from custom_components.geodrops.binary_sensor import BINARY_SENSOR_DESCRIPTIONS
from custom_components.geodrops.sensor import (
    LAST_READING_DESCRIPTION,
    SENSOR_DESCRIPTIONS,
    WATERING_DESCRIPTIONS,
)
from custom_components.geodrops.switch import ACTIVE_DESCRIPTION
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
    label_registry as lr,
)
from homeassistant.util import dt as dt_util
from tests.common import (
    BACK,
    FRONT,
    SUBENTRY_TYPE,
    fresh_reading,
    probe_device,
    probe_entry,
    serials,
    subentry_of,
)
from tests.ha import (
    DEVICE_NAME_BEFORE_ENTITY_NAME,
    ONE_ENTRY_PER_DEVICE,
    MockConfigEntry,
    device_links,
)

SIDE = {"serial": "CCC333", "device_id": 1003, "name": "Side"}

# Every entity of a probe: its platform and description.
DESCRIPTIONS = (
    *(("sensor", d) for d in SENSOR_DESCRIPTIONS),
    ("sensor", LAST_READING_DESCRIPTION),
    *(("sensor", d) for d in WATERING_DESCRIPTIONS),
    *(("binary_sensor", d) for d in BINARY_SENSOR_DESCRIPTIONS),
    ("switch", ACTIVE_DESCRIPTION),
)


@pytest.fixture
def removals(hass):
    """Collect the id of every device and entity removed from the registries.

    Home Assistant gives a deleted entity its entity id and settings back when
    the integration adds it again, so a wrongly deleted one can look untouched
    afterwards. Nothing may be removed in the first place.
    """
    removed = []

    @callback
    def _removed(event):
        if event.data["action"] == "remove":
            removed.append(event.data.get("entity_id") or event.data["device_id"])

    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _removed)
    hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _removed)
    return removed


def _old_entry(hass, *probes, minor_version=3, **options):
    """Return a version 1 entry, its probes in the options."""
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id="p",
        version=1,
        minor_version=minor_version,
        data={const.CONF_PROJECT_ID: "p", const.CONF_CREDENTIALS_JSON: '{"type":"x"}'},
        options={const.CONF_DEVICES: [dict(p) for p in probes], **options},
    )
    entry.add_to_hass(hass)
    return entry


def _register(hass, entry, probe):
    """Put a probe's device and its 28 entities in the registries, as version 1 did.

    They are on the entry, not on a subentry.
    """
    serial, name = probe["serial"], probe["name"]
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(const.DOMAIN, serial)},
        name=name,
        manufacturer="GeoDrops",
        model="GeoDrops Droplet",
        serial_number=serial,
    )
    entities = er.async_get(hass)
    for platform, description in DESCRIPTIONS:
        entities.async_get_or_create(
            platform,
            const.DOMAIN,
            f"{serial}_{description.key}",
            config_entry=entry,
            device_id=device.id,
            suggested_object_id=f"{name} {description.key}",
            has_entity_name=True,
            disabled_by=None
            if description.entity_registry_enabled_default
            else er.RegistryEntryDisabler.INTEGRATION,
        )
    return device


def _entity_id(hass, serial, key):
    (found,) = [
        e.entity_id
        for e in er.async_get(hass).entities.values()
        if e.platform == const.DOMAIN and e.unique_id == f"{serial}_{key}"
    ]
    return found


def _old_install(hass, minor_version=3):
    """Return the entry of a lived-in install on entry version 1.

    Front has been customised by its user and is silent and uncalibrated, so
    it has repairs. Back is out of service. Side's device is disabled.
    """
    garden = ar.async_get(hass).async_create("Garden")
    lawn = lr.async_get(hass).async_create("Lawn")
    entry = _old_entry(
        hass,
        {**FRONT, "area_id": garden.id},
        {**BACK, "active": False},
        SIDE,
        minor_version=minor_version,
        **{const.CONF_LOOKBACK_HOURS: 24},
    )
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    front = _register(hass, entry, FRONT)
    _register(hass, entry, BACK)
    side = _register(hass, entry, SIDE)

    devices.async_update_device(
        front.id, name_by_user="Lawn probe", area_id=garden.id, labels={lawn.label_id}
    )
    entities.async_update_entity(
        _entity_id(hass, "AAA111", "moisture"),
        name="Lawn moisture",
        icon="mdi:grass",
        new_entity_id="sensor.lawn_moisture",
    )
    entities.async_update_entity(
        _entity_id(hass, "AAA111", "battery"),
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    entities.async_update_entity(
        _entity_id(hass, "AAA111", "qcn"), hidden_by=er.RegistryEntryHider.USER
    )
    # One the integration leaves disabled, which the user enabled.
    entities.async_update_entity(
        _entity_id(hass, "AAA111", "battery_voltage"), disabled_by=None
    )
    if minor_version < 2:
        # Battery Status was disabled by default then; the 1.2 step enables it.
        entities.async_update_entity(
            _entity_id(hass, "AAA111", "battery_poor"),
            disabled_by=er.RegistryEntryDisabler.INTEGRATION,
        )
    devices.async_update_device(side.id, disabled_by=dr.DeviceEntryDisabler.USER)
    for entity in er.async_entries_for_device(entities, side.id):
        entities.async_update_entity(
            entity.entity_id, disabled_by=er.RegistryEntryDisabler.DEVICE
        )

    # Front's offline repair, which its user has ignored. Before 1.3 its id
    # ended in the serial and it was persistent.
    old_ids = minor_version < 3
    ir.async_create_issue(
        hass,
        const.DOMAIN,
        f"probe_offline_{entry.entry_id}_{'AAA111' if old_ids else front.id}",
        is_fixable=False,
        is_persistent=old_ids,
        severity=ir.IssueSeverity.WARNING,
        translation_key="probe_offline",
        translation_placeholders={"name": "Front", "serial": "AAA111", "hours": "24"},
    )
    ir.async_ignore_issue(
        hass,
        const.DOMAIN,
        f"probe_offline_{entry.entry_id}_{'AAA111' if old_ids else front.id}",
        True,
    )
    return entry


def _registered(hass, entry):
    """Return everything criterion 9 says a probe keeps, by serial.

    An entity registry entry's own id changes if the entry is deleted and
    created again, even when it gets its entity id back, so it stands for
    "the same entity"; history and statistics follow the entity id.
    """
    snapshot = {}
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        ((_, serial),) = device.identifiers
        snapshot[serial] = {
            "device": {
                "id": device.id,
                "name": device.name,
                "name_by_user": device.name_by_user,
                "area_id": device.area_id,
                "labels": set(device.labels),
                "disabled_by": device.disabled_by,
            },
            "entities": {
                e.unique_id: {
                    "id": e.id,
                    "entity_id": e.entity_id,
                    "device_id": e.device_id,
                    "name": e.name,
                    "icon": e.icon,
                    "disabled_by": e.disabled_by,
                    "hidden_by": e.hidden_by,
                }
                for e in er.async_entries_for_device(
                    er.async_get(hass), device.id, include_disabled_entities=True
                )
            },
        }
    return snapshot


def _assert_linked(hass, entry, serial):
    """Assert the probe's device and all its entities are on its subentry."""
    subentry_id = subentry_of(entry, serial).subentry_id
    device = probe_device(hass, entry, serial)
    assert device_links(device) == {(entry.entry_id, subentry_id)}
    entities = er.async_entries_for_device(
        er.async_get(hass), device.id, include_disabled_entities=True
    )
    assert len(entities) == len(DESCRIPTIONS) == 28
    assert {e.config_entry_id for e in entities} == {entry.entry_id}
    assert {e.config_subentry_id for e in entities} == {subentry_id}


def _silent_and_uncalibrated():
    return fresh_reading(
        next_action=frozenset({"ATT_DW_NEW"}),
        read_at=dt_util.utcnow() - timedelta(hours=30),
    )


async def _start(hass, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


# --- The upgrade -------------------------------------------------------------------


@pytest.mark.parametrize("minor_version", [1, 2, 3])
async def test_upgrade_turns_each_probe_into_a_subentry_and_keeps_everything(
    hass, fetch, removals, minor_version
):
    # Subentries spec criteria 9 and 10, and the edge case "order of the link
    # calls": the device and every entity registry entry survive.
    entry = _old_install(hass, minor_version)
    before = _registered(hass, entry)
    front_device = before["AAA111"]["device"]["id"]
    garden = before["AAA111"]["device"]["area_id"]
    fetch.readings[1001] = _silent_and_uncalibrated()

    await _start(hass, entry)

    # No user action, and no second load.
    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 3)
    # Side's device is disabled, so it is not polled, as before.
    fetch.assert_awaited_once_with([1001, 1002], 24)
    # `devices` is gone from the options; the settings stay.
    assert dict(entry.options) == {const.CONF_LOOKBACK_HOURS: 24}
    assert [
        (s.subentry_type, s.title, s.unique_id, dict(s.data))
        for s in entry.subentries.values()
    ] == [
        (SUBENTRY_TYPE, "Front", "AAA111", {"device_id": 1001, "area_id": garden}),
        (SUBENTRY_TYPE, "Back", "BBB222", {"device_id": 1002, "active": False}),
        (SUBENTRY_TYPE, "Side", "CCC333", {"device_id": 1003}),
    ]

    # The same devices and entities, now on their subentries.
    assert removals == []
    expected = before
    if minor_version < 2:
        expected["AAA111"]["entities"]["AAA111_battery_poor"]["disabled_by"] = None
    assert _registered(hass, entry) == expected
    for serial in ("AAA111", "BBB222", "CCC333"):
        _assert_linked(hass, entry, serial)
    registry = er.async_get(hass)
    assert len(er.async_entries_for_config_entry(registry, entry.entry_id)) == 3 * 28
    # And no other: nothing was created beside them.
    assert {e.id for e in registry.entities.values() if e.platform == const.DOMAIN} == {
        e.id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }

    # What the user changed is still in effect.
    moisture = hass.states.get("sensor.lawn_moisture")
    assert moisture.attributes["friendly_name"] == (
        "Lawn probe Lawn moisture"
        if DEVICE_NAME_BEFORE_ENTITY_NAME
        else "Lawn moisture"
    )
    assert moisture.attributes["icon"] == "mdi:grass"
    assert hass.states.get(_entity_id(hass, "AAA111", "battery")) is None
    assert hass.states.get(_entity_id(hass, "AAA111", "battery_voltage")) is not None
    assert hass.states.get(_entity_id(hass, "CCC333", "active")) is None
    # The Active state: Back is still out of service.
    assert hass.states.get(_entity_id(hass, "BBB222", "active")).state == "off"
    assert (
        hass.states.get(_entity_id(hass, "BBB222", "moisture")).state
        == STATE_UNAVAILABLE
    )
    assert hass.states.get(_entity_id(hass, "AAA111", "active")).state == "on"

    # Repair issue ids don't change: they end in the device id, which is kept.
    issues = {
        issue_id: issue
        for (domain, issue_id), issue in ir.async_get(hass).issues.items()
        if domain == const.DOMAIN
    }
    offline = f"probe_offline_{entry.entry_id}_{front_device}"
    assert set(issues) == {
        offline,
        f"max_moisture_required_{entry.entry_id}_{front_device}",
    }
    assert issues[offline].active
    assert issues[offline].dismissed_version is not None  # still ignored


async def test_upgrade_does_not_move_a_device_by_adding_its_entities(
    hass, fetch, caplog
):
    # Subentries spec edge case: Home Assistant deprecates an integration that
    # moves a device by adding entities under another subentry. The upgrade
    # moves it itself, so Home Assistant has nothing to report.
    entry = _old_install(hass)
    await _start(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    for serial in ("AAA111", "BBB222", "CCC333"):
        _assert_linked(hass, entry, serial)
    assert "different config subentry" not in caplog.text
    assert "deprecated" not in caplog.text


async def test_upgrade_leaves_another_integrations_entity_on_a_probes_device(
    hass, fetch, removals
):
    # Helpers can add an entity of their own to a probe's device. It belongs
    # to another config entry, so it must not be given our subentry.
    entry = _old_entry(hass, FRONT)
    device = _register(hass, entry, FRONT)
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    theirs = er.async_get(hass).async_get_or_create(
        "sensor", "other", "x", config_entry=other, device_id=device.id
    )

    await _start(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert removals == []
    still_theirs = er.async_get(hass).async_get(theirs.entity_id)
    assert still_theirs.id == theirs.id
    assert still_theirs.config_entry_id == other.entry_id
    assert still_theirs.config_subentry_id is None
    assert still_theirs.device_id == device.id
    ours = [
        e
        for e in er.async_entries_for_device(
            er.async_get(hass), device.id, include_disabled_entities=True
        )
        if e.config_entry_id == entry.entry_id
    ]
    assert len(ours) == 28
    assert {e.config_subentry_id for e in ours} == {
        subentry_of(entry, "AAA111").subentry_id
    }


async def test_upgrade_of_a_probe_that_has_no_device_yet(hass, fetch):
    # Subentries spec edge case: it still gets its subentry, and setup then
    # creates its device and entities there.
    entry = _old_entry(hass, FRONT, {**BACK, "area_id": "nowhere"})
    _register(hass, entry, FRONT)

    await _start(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 3)
    assert serials(entry) == ["AAA111", "BBB222"]
    _assert_linked(hass, entry, "AAA111")
    _assert_linked(hass, entry, "BBB222")
    assert probe_device(hass, entry, "BBB222").name == "Back"


async def test_upgrade_keeps_the_first_of_duplicate_serials(hass, fetch):
    # Subentries spec edge case.
    entry = _old_entry(
        hass,
        FRONT,
        {"serial": "AAA111", "device_id": 9999, "name": "Copy"},
        BACK,
    )
    _register(hass, entry, FRONT)

    await _start(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert [
        (s.title, s.unique_id, dict(s.data)) for s in entry.subentries.values()
    ] == [
        ("Front", "AAA111", {"device_id": 1001}),
        ("Back", "BBB222", {"device_id": 1002}),
    ]
    fetch.assert_awaited_once_with([1001, 1002], const.DEFAULT_LOOKBACK_HOURS)


@pytest.mark.parametrize("options", [{}, {const.CONF_DEVICES: []}])
async def test_upgrade_of_an_entry_without_probes(hass, fetch, options):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id="p",
        version=1,
        minor_version=3,
        data={const.CONF_PROJECT_ID: "p", const.CONF_CREDENTIALS_JSON: '{"type":"x"}'},
        options={**options, const.CONF_SCAN_INTERVAL: 30},
    )
    entry.add_to_hass(hass)

    await _start(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 3)
    assert dict(entry.options) == {const.CONF_SCAN_INTERVAL: 30}
    assert serials(entry) == []
    fetch.assert_not_awaited()


async def test_an_entry_already_on_subentries_is_not_migrated_again(hass, fetch):
    # A newer minor version of the same layout (written by a later release
    # that was then downgraded to this one) loads as it is.
    entry = probe_entry(FRONT, minor_version=4, options={const.CONF_DEVICES: [BACK]})
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry) is True

    assert (entry.version, entry.minor_version) == (2, 4)
    assert serials(entry) == ["AAA111"]
    assert entry.options == {const.CONF_DEVICES: [BACK]}  # leftovers are left
    await _start(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    fetch.assert_awaited_once_with([1001], const.DEFAULT_LOOKBACK_HOURS)


# --- When it goes wrong --------------------------------------------------------------


async def test_upgrade_that_fails_part_way_resumes_without_duplicates(
    hass, fetch, removals
):
    # Subentries spec edge case: the entry stays at 1.3 with its options
    # intact and shows "Migration error"; the next start finishes the job.
    entry = _old_install(hass)
    before = _registered(hass, entry)
    options = dict(entry.options)
    update_entity = er.EntityRegistry.async_update_entity

    def _fail_at_back(registry, entity_id, **changes):
        """Fail once Front is linked: Back's first entity can't be written."""
        entity = registry.async_get(entity_id)
        if "config_subentry_id" in changes and entity.unique_id.startswith("BBB222"):
            raise RuntimeError("the registry could not be written")
        return update_entity(registry, entity_id, **changes)

    with patch.object(er.EntityRegistry, "async_update_entity", _fail_at_back):
        await _start(hass, entry)

    assert entry.state is ConfigEntryState.MIGRATION_ERROR
    assert (entry.version, entry.minor_version) == (1, 3)
    assert dict(entry.options) == options
    fetch.assert_not_awaited()
    # Nothing was lost on the way.
    assert _registered(hass, entry) == before

    # The next start.
    entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    await _start(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 3)
    assert serials(entry) == ["AAA111", "BBB222", "CCC333"]  # no duplicates
    assert const.CONF_DEVICES not in entry.options
    assert removals == []
    assert _registered(hass, entry) == before
    for serial in ("AAA111", "BBB222", "CCC333"):
        _assert_linked(hass, entry, serial)


async def test_setup_links_what_a_crash_left_unlinked(hass, fetch, removals, caplog):
    # Subentries spec edge case: Home Assistant was killed after it saved the
    # migrated entry but before it saved the registries, which still have the
    # devices and entities on the entry itself. Setup repairs that, the same
    # way: nothing is deleted and created again.
    entry = probe_entry(FRONT, BACK)
    entry.add_to_hass(hass)
    _register(hass, entry, FRONT)
    _register(hass, entry, BACK)
    er.async_get(hass).async_update_entity(
        _entity_id(hass, "AAA111", "moisture"), new_entity_id="sensor.lawn_moisture"
    )
    before = _registered(hass, entry)
    assert device_links(probe_device(hass, entry, "AAA111")) == {(entry.entry_id, None)}

    await _start(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert removals == []
    assert _registered(hass, entry) == before
    _assert_linked(hass, entry, "AAA111")
    _assert_linked(hass, entry, "BBB222")
    assert hass.states.get("sensor.lawn_moisture").state == "42.0"
    assert "different config subentry" not in caplog.text


async def test_setup_changes_nothing_when_everything_is_linked(hass, fetch):
    # The link step runs at every setup; normally it finds nothing to do.
    entry = probe_entry(FRONT, BACK)
    entry.add_to_hass(hass)
    await _start(hass, entry)
    before = _registered(hass, entry)
    modified = {
        e.entity_id: e.modified_at
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert len(modified) == 2 * 28

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert _registered(hass, entry) == before
    assert {
        e.entity_id: e.modified_at
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    } == modified


# --- Home Assistant before 2026.8 ------------------------------------------------------


@contextmanager
def _registry_of_2026_3(fail_leaving_the_entry=0):
    """Give the device registry Home Assistant 2026.3.0's async_update_device.

    It yields the calls made: ("entity", entity id, subentry id) for each
    entity put on a subentry, and ("device", device id, arguments). Where Home
    Assistant still has the old method, the calls go on to it. Where it
    doesn't, this stands in for it: once a device has been added to a subentry
    and then taken off the entry itself, it moves the device the new way.
    Until that second call the device is, as far as the stand-in goes, on both.

    `fail_leaving_the_entry` makes that many of the second calls raise.
    """
    unset = object()
    calls = []
    added = {}  # device id -> the subentry it was added to
    failures = [RuntimeError("the registry could not be written")]
    failures *= fail_leaving_the_entry
    move = dr.DeviceRegistry.async_update_device
    update_entity = er.EntityRegistry.async_update_entity
    has_old_method = "new_config_subentry_id" not in inspect.signature(move).parameters
    assert has_old_method is not ONE_ENTRY_PER_DEVICE

    def _update_device_2026_3(
        registry,
        device_id,
        *,
        add_config_entry_id=unset,
        add_config_subentry_id=unset,
        remove_config_entry_id=unset,
        remove_config_subentry_id=unset,
    ):
        arguments = {
            name: value
            for name, value in (
                ("add_config_entry_id", add_config_entry_id),
                ("add_config_subentry_id", add_config_subentry_id),
                ("remove_config_entry_id", remove_config_entry_id),
                ("remove_config_subentry_id", remove_config_subentry_id),
            )
            if value is not unset
        }
        calls.append(("device", device_id, arguments))
        if add_config_subentry_id is not unset:
            added[device_id] = add_config_subentry_id
        if remove_config_entry_id is not unset and failures:
            raise failures.pop()
        if has_old_method:
            return move(registry, device_id, **arguments)
        if remove_config_entry_id is not unset:
            # Only now is the device on its subentry alone.
            move(registry, device_id, new_config_subentry_id=added[device_id])
        return registry.async_get(device_id)

    def _record_entity(registry, entity_id, **changes):
        if "config_subentry_id" in changes:
            calls.append(("entity", entity_id, changes["config_subentry_id"]))
        return update_entity(registry, entity_id, **changes)

    with (
        patch.object(dr.DeviceRegistry, "async_update_device", _update_device_2026_3),
        patch.object(er.EntityRegistry, "async_update_entity", _record_entity),
    ):
        yield calls


async def test_devices_are_linked_in_two_calls_where_they_cannot_be_moved(
    hass, removals
):
    # Subentries spec edge case. Home Assistant 2026.3.0's async_update_device
    # has no `new_config_subentry_id`: a device is put on a subentry with
    # `add_config_entry_id` and `add_config_subentry_id`, and taken off the
    # entry itself with `remove_config_entry_id` and
    # `remove_config_subentry_id=None`, in two calls. One call with all four
    # deletes the device there, and removing first does too. Newer versions
    # can't run that code, so there the registry method is replaced by one with
    # the old parameters. CI's run on the oldest version uses the real one.
    entry = _old_install(hass)
    before = _registered(hass, entry)

    with _registry_of_2026_3() as calls:
        assert await async_migrate_entry(hass, entry) is True

    assert (entry.version, entry.minor_version) == (2, 3)
    for serial in ("AAA111", "BBB222", "CCC333"):
        subentry_id = subentry_of(entry, serial).subentry_id
        device_id = before[serial]["device"]["id"]
        entity_ids = {e["entity_id"] for e in before[serial]["entities"].values()}
        device_calls = [c for c in calls if c[0] == "device" and c[1] == device_id]
        # Two calls: add to the subentry, then leave the entry itself.
        assert [c[2] for c in device_calls] == [
            {
                "add_config_entry_id": entry.entry_id,
                "add_config_subentry_id": subentry_id,
            },
            {
                "remove_config_entry_id": entry.entry_id,
                "remove_config_subentry_id": None,
            },
        ]
        # Every entity of the device was linked, and before the device was.
        first_device_call = calls.index(device_calls[0])
        linked = [c for c in calls[:first_device_call] if c[0] == "entity"]
        assert {c[1] for c in linked if c[2] == subentry_id} == entity_ids
    assert removals == []
    assert _registered(hass, entry) == before
    for serial in ("AAA111", "BBB222", "CCC333"):
        _assert_linked(hass, entry, serial)


async def test_device_left_on_the_entry_and_its_subentry_is_repaired_at_the_next_start(
    hass, fetch, removals
):
    # On Home Assistant 2026.3.0 the second of the two calls can fail, which
    # leaves the first probe's device on both the entry and its subentry. The
    # upgrade fails, and the next start links the device again, in the same
    # two calls and in the same order, and finishes.
    entry = _old_install(hass)
    before = _registered(hass, entry)
    front = before["AAA111"]["device"]["id"]

    with _registry_of_2026_3(fail_leaving_the_entry=1) as calls:
        await _start(hass, entry)
        assert entry.state is ConfigEntryState.MIGRATION_ERROR
        assert (entry.version, entry.minor_version) == (1, 3)
        assert const.CONF_DEVICES in entry.options
        assert [list(c[2]) for c in calls if c[0] == "device"] == [
            ["add_config_entry_id", "add_config_subentry_id"],
            ["remove_config_entry_id", "remove_config_subentry_id"],
        ]
        calls.clear()

        # The next start.
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
        await _start(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 3)
    assert serials(entry) == ["AAA111", "BBB222", "CCC333"]
    subentry_id = subentry_of(entry, "AAA111").subentry_id
    # Front's device again: added to the same subentry, then off the entry.
    assert [c[2] for c in calls if c[0] == "device" and c[1] == front][:2] == [
        {"add_config_entry_id": entry.entry_id, "add_config_subentry_id": subentry_id},
        {"remove_config_entry_id": entry.entry_id, "remove_config_subentry_id": None},
    ]
    assert removals == []
    assert _registered(hass, entry) == before
    for serial in ("AAA111", "BBB222", "CCC333"):
        _assert_linked(hass, entry, serial)
