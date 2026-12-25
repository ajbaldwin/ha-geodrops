"""Probes as config subentries, on a loaded entry.

Adding, renaming or deleting a probe reloads the integration once; so does
saving a new key or project. Turning a probe's Active switch does not. The
forms themselves are in test_subentry_flow.py, the upgrade in test_migration.py.
"""

from datetime import timedelta

from aiogeodrops import GeoDropsAuthError, GeoDropsQueryError
import pytest

from custom_components.geodrops import const
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.util import dt as dt_util
from tests.common import (
    BACK,
    FRONT,
    SUBENTRY_TYPE,
    fresh_reading,
    patch_client,
    probe_device,
    probe_entry,
    probe_issue_id,
    serials,
    subentry_of,
    submit_key,
)
from tests.ha import device_links


@pytest.fixture(autouse=True)
async def _unload_reloaded_entries(hass):
    """Unload what the tests reloaded, so no coordinator or retry timer lingers."""
    yield
    await hass.async_block_till_done()
    for entry in hass.config_entries.async_entries(const.DOMAIN):
        if entry.state in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY):
            await hass.config_entries.async_unload(entry.entry_id)


async def _loaded(hass, *probes, options=None):
    entry = probe_entry(*probes, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


async def _add_probe(hass, entry, probe=BACK, **extra):
    """Add a probe through the "Add probe" form."""
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE), context={"source": SOURCE_USER}
    )
    found = fresh_reading(probe["device_id"])
    with patch_client("lookup_serial", return_value=found):
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"],
            {const.DEV_SERIAL: probe["serial"], const.DEV_NAME: probe["name"], **extra},
        )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result


async def _rename_in_the_flow(hass, entry, serial, name):
    """Rename a probe through its "Rename probe" form."""
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE),
        context={
            "source": SOURCE_RECONFIGURE,
            "subentry_id": subentry_of(entry, serial).subentry_id,
        },
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {const.DEV_NAME: name}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"


async def _rename_by_title(hass, entry, serial, name):
    """Rename a probe as Home Assistant's own subentry title update does."""
    hass.config_entries.async_update_subentry(
        entry, subentry_of(entry, serial), title=name
    )


def _entities(hass, entry, serial):
    """Return a probe's entity registry entries, by unique id."""
    return {
        e.unique_id: e
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.unique_id.startswith(f"{serial}_")
    }


def _identity(hass, entry, serial):
    """Return what must not change about a probe's device and entities.

    An entity registry entry's own id changes if the entry is deleted and
    created again, even when it gets the same entity id back; history and
    statistics follow the entity id.
    """
    device = probe_device(hass, entry, serial)
    return {
        "device": (device.id, device.area_id, device.disabled_by),
        "entities": {
            unique_id: (e.id, e.entity_id, e.device_id, e.disabled_by, e.hidden_by)
            for unique_id, e in _entities(hass, entry, serial).items()
        },
    }


def _issues(hass):
    return sorted(
        issue_id
        for domain, issue_id in ir.async_get(hass).issues
        if domain == const.DOMAIN
    )


def _state(hass, entity_id):
    return hass.states.get(entity_id).state


async def _switch(hass, entity_id, service):
    await hass.services.async_call(
        "switch", service, {"entity_id": entity_id}, blocking=True
    )
    await hass.async_block_till_done()


# --- Each probe is a subentry with its own device and entities ---------------------


async def test_each_probes_device_and_entities_belong_to_its_subentry(hass, fetch):
    # Subentries spec criterion 1, and what makes criterion 6 work: Home
    # Assistant removes a deleted subentry's device and entities itself.
    entry = await _loaded(hass, FRONT, BACK)
    fetch.assert_awaited_once_with([1001, 1002], const.DEFAULT_LOOKBACK_HOURS)
    for serial, name in (("AAA111", "Front"), ("BBB222", "Back")):
        subentry_id = subentry_of(entry, serial).subentry_id
        device = probe_device(hass, entry, serial)
        assert device.name == name
        assert device_links(device) == {(entry.entry_id, subentry_id)}
        entities = _entities(hass, entry, serial)
        assert len(entities) == 28
        assert {e.config_subentry_id for e in entities.values()} == {subentry_id}
        assert {e.device_id for e in entities.values()} == {device.id}
        domains = [e.domain for e in entities.values()]
        assert {d: domains.count(d) for d in set(domains)} == {
            "sensor": 23,
            "binary_sensor": 4,
            "switch": 1,
        }
    assert (
        len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 2
    )


# --- Add probe -----------------------------------------------------------------


async def test_adding_a_probe_creates_its_device_and_entities_with_one_reload(
    hass, fetch
):
    # Subentries spec criterion 1.
    entry = await _loaded(hass, FRONT)
    front_before = _identity(hass, entry, "AAA111")
    garden = ar.async_get(hass).async_create("Garden")

    await _add_probe(hass, entry, **{const.DEV_AREA: garden.id})

    assert fetch.await_count == 2  # reloaded exactly once
    fetch.assert_awaited_with([1001, 1002], const.DEFAULT_LOOKBACK_HOURS)
    assert entry.state is ConfigEntryState.LOADED
    assert serials(entry) == ["AAA111", "BBB222"]
    subentry_id = subentry_of(entry, "BBB222").subentry_id
    device = probe_device(hass, entry, "BBB222")
    assert device.name == "Back"
    assert device.area_id == garden.id
    assert device_links(device) == {(entry.entry_id, subentry_id)}
    entities = _entities(hass, entry, "BBB222")
    assert len(entities) == 28
    assert {e.config_subentry_id for e in entities.values()} == {subentry_id}
    # By unique id: Home Assistant puts the area in a new entity's id.
    assert _state(hass, entities["BBB222_moisture"].entity_id) == "42.0"
    assert _state(hass, entities["BBB222_max_moisture_required"].entity_id) == "off"
    assert _state(hass, entities["BBB222_active"].entity_id) == "on"
    # The probe that was there is as it was.
    assert _identity(hass, entry, "AAA111") == front_before
    assert _state(hass, "sensor.front_dominant_moisture") == "42.0"


async def test_probe_found_only_by_the_7_day_search_is_added_without_data(hass, fetch):
    # Subentries spec edge case: it hasn't reported within the lookback, so
    # its sensors are unavailable until it does.
    entry = await _loaded(hass, FRONT)
    fetch.readings[1002] = None
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE), context={"source": SOURCE_USER}
    )
    with patch_client(
        "lookup_serial", side_effect=[None, fresh_reading(1002)]
    ) as lookup:
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {const.DEV_SERIAL: "BBB222", const.DEV_NAME: "Back"}
        )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert lookup.await_args_list[-1].args == ("BBB222", const.MAX_LOOKBACK_HOURS)
    assert serials(entry) == ["AAA111", "BBB222"]
    assert _state(hass, "sensor.back_dominant_moisture") == STATE_UNAVAILABLE
    assert _state(hass, "switch.back_active") == "on"

    fetch.readings[1002] = fresh_reading(1002)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "sensor.back_dominant_moisture") == "42.0"


# --- Rename probe ----------------------------------------------------------------


@pytest.mark.parametrize("rename", [_rename_in_the_flow, _rename_by_title])
async def test_renaming_a_probe_renames_its_device_and_entities_only(
    hass, fetch, rename
):
    # Subentries spec criterion 5, and its edge case: a rename from outside
    # the flow (Home Assistant's own subentry title update) behaves the same.
    entry = await _loaded(hass, FRONT, BACK)
    garden = ar.async_get(hass).async_create("Garden")
    dr.async_get(hass).async_update_device(
        probe_device(hass, entry, "AAA111").id, area_id=garden.id
    )
    await _switch(hass, "switch.front_active", "turn_off")
    before = _identity(hass, entry, "AAA111")
    back_before = _identity(hass, entry, "BBB222")
    assert fetch.await_count == 1

    await rename(hass, entry, "AAA111", "Lawn")
    await hass.async_block_till_done()

    assert fetch.await_count == 2  # reloaded exactly once
    assert entry.state is ConfigEntryState.LOADED
    assert [s.title for s in entry.subentries.values()] == ["Lawn", "Back"]
    device = probe_device(hass, entry, "AAA111")
    assert device.name == "Lawn"
    assert device.name_by_user is None
    # Entity ids, unique ids, area and registry entries (so history) are kept.
    assert _identity(hass, entry, "AAA111") == before
    assert device.area_id == garden.id
    assert hass.states.get("sensor.lawn_dominant_moisture") is None
    switch = hass.states.get("switch.front_active")
    assert switch.attributes["friendly_name"] == "Lawn Active"
    assert (
        hass.states.get("sensor.front_last_reading").attributes["friendly_name"]
        == "Lawn Last Reading"
    )
    # Subentries spec criterion 7: Active survives the rename.
    assert switch.state == "off"
    assert subentry_of(entry, "AAA111").data[const.DEV_ACTIVE] is False
    assert _state(hass, "sensor.front_dominant_moisture") == STATE_UNAVAILABLE
    # The other probe is untouched.
    assert _identity(hass, entry, "BBB222") == back_before
    assert probe_device(hass, entry, "BBB222").name == "Back"


async def test_a_name_set_on_the_device_page_still_wins_after_a_rename(hass, fetch):
    # Subentries spec edge case.
    entry = await _loaded(hass, FRONT)
    dr.async_get(hass).async_update_device(
        probe_device(hass, entry, "AAA111").id, name_by_user="My probe"
    )
    await hass.async_block_till_done()

    await _rename_in_the_flow(hass, entry, "AAA111", "Lawn")
    await hass.async_block_till_done()

    device = probe_device(hass, entry, "AAA111")
    assert device.name == "Lawn"
    assert device.name_by_user == "My probe"
    assert (
        hass.states.get("switch.front_active").attributes["friendly_name"]
        == "My probe Active"
    )


async def test_repairs_name_the_probe_by_its_new_name(hass, fetch):
    entry = await _loaded(hass, FRONT)
    await _rename_in_the_flow(hass, entry, "AAA111", "Lawn")
    await hass.async_block_till_done()
    fetch.readings[1001] = fresh_reading(next_action=frozenset({"ATT_DW_NEW"}))
    await entry.runtime_data.async_refresh()
    issue = ir.async_get(hass).async_get_issue(
        const.DOMAIN, probe_issue_id(hass, entry, "max_moisture_required", "AAA111")
    )
    assert issue.translation_placeholders == {"name": "Lawn", "serial": "AAA111"}


# --- Delete --------------------------------------------------------------------


async def test_deleting_a_probe_removes_its_device_entities_and_repairs(
    hass, fetch, caplog
):
    # Subentries spec criterion 6.
    fetch.readings[1001] = fresh_reading(
        next_action=frozenset({"ATT_DW_NEW"}),
        read_at=dt_util.utcnow() - timedelta(hours=30),
    )
    entry = await _loaded(hass, FRONT, BACK)
    assert _issues(hass) == sorted(
        [
            probe_issue_id(hass, entry, "max_moisture_required", "AAA111"),
            probe_issue_id(hass, entry, "probe_offline", "AAA111"),
        ]
    )
    front_device = probe_device(hass, entry, "AAA111")
    front_entities = _entities(hass, entry, "AAA111")
    back_before = _identity(hass, entry, "BBB222")

    hass.config_entries.async_remove_subentry(
        entry, subentry_of(entry, "AAA111").subentry_id
    )
    await hass.async_block_till_done()

    assert serials(entry) == ["BBB222"]
    assert dr.async_get(hass).async_get(front_device.id) is None
    assert probe_device(hass, entry, "AAA111") is None
    assert _entities(hass, entry, "AAA111") == {}
    for entity in front_entities.values():
        assert hass.states.get(entity.entity_id) is None, entity.entity_id
    assert _issues(hass) == []
    # No longer polled, after exactly one reload.
    assert fetch.await_count == 2
    fetch.assert_awaited_with([1002], const.DEFAULT_LOOKBACK_HOURS)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.device_ids == [1002]
    # The other probe is untouched.
    assert _identity(hass, entry, "BBB222") == back_before
    assert _state(hass, "sensor.back_dominant_moisture") == "42.0"
    # Nothing on the way used an API Home Assistant has deprecated.
    assert "deprecated" not in caplog.text


async def test_deleted_probes_repairs_go_even_if_the_next_poll_fails(hass, fetch):
    # Subentries spec edge case: a poll clears a removed probe's repairs, but
    # the poll of the reload that follows a delete can fail.
    fetch.readings[1001] = fresh_reading(next_action=frozenset({"ATT_DW_NEW"}))
    fetch.readings[1002] = fresh_reading(1002, next_action=frozenset({"ATT_DW_NEW"}))
    entry = await _loaded(hass, FRONT, BACK)
    back_issue = probe_issue_id(hass, entry, "max_moisture_required", "BBB222")
    assert len(_issues(hass)) == 2

    fetch.side_effect = GeoDropsQueryError("503")
    hass.config_entries.async_remove_subentry(
        entry, subentry_of(entry, "AAA111").subentry_id
    )
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    # The probe that is still there keeps its repair.
    assert _issues(hass) == [back_issue]


async def test_deleting_the_last_probe_leaves_an_entry_that_can_add_one(hass, fetch):
    # Subentries spec edge case: the entry stays, polls nothing, and Add
    # probe still works.
    entry = await _loaded(hass, FRONT)

    hass.config_entries.async_remove_subentry(
        entry, subentry_of(entry, "AAA111").subentry_id
    )
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert serials(entry) == []
    assert dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id) == []
    assert er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id) == []
    assert fetch.await_count == 1  # with no probes there is nothing to query
    await entry.runtime_data.async_refresh()
    assert entry.runtime_data.last_update_success
    assert fetch.await_count == 1

    await _add_probe(hass, entry)
    assert serials(entry) == ["BBB222"]
    assert _state(hass, "sensor.back_dominant_moisture") == "42.0"
    fetch.assert_awaited_with([1002], const.DEFAULT_LOOKBACK_HOURS)


async def test_a_deleted_probe_can_be_added_again(hass, fetch):
    entry = await _loaded(hass, FRONT, BACK)
    hass.config_entries.async_remove_subentry(
        entry, subentry_of(entry, "BBB222").subentry_id
    )
    await hass.async_block_till_done()

    await _add_probe(hass, entry)

    assert serials(entry) == ["AAA111", "BBB222"]
    assert len(_entities(hass, entry, "BBB222")) == 28
    assert _state(hass, "sensor.back_dominant_moisture") == "42.0"


# --- Active ----------------------------------------------------------------------


async def test_active_is_stored_in_the_subentry_without_a_reload(hass, fetch):
    # Subentries spec criterion 7.
    entry = await _loaded(hass, FRONT, BACK)

    await _switch(hass, "switch.back_active", "turn_off")

    assert fetch.await_count == 1  # not reloaded
    assert entry.state is ConfigEntryState.LOADED
    assert subentry_of(entry, "BBB222").data[const.DEV_ACTIVE] is False
    assert const.DEV_ACTIVE not in subentry_of(entry, "AAA111").data
    assert const.CONF_DEVICES not in entry.options
    # At once, not at the next poll.
    assert _state(hass, "switch.back_active") == "off"
    assert _state(hass, "sensor.back_dominant_moisture") == STATE_UNAVAILABLE
    assert _state(hass, "sensor.front_dominant_moisture") == "42.0"

    await _switch(hass, "switch.back_active", "turn_on")
    assert fetch.await_count == 1
    assert const.DEV_ACTIVE not in subentry_of(entry, "BBB222").data
    assert _state(hass, "sensor.back_dominant_moisture") == "42.0"


async def test_active_survives_a_restart(hass, fetch):
    # Subentries spec criterion 7. A restart sets the entry up from what is
    # stored, as a reload does.
    entry = await _loaded(hass, FRONT)
    await _switch(hass, "switch.front_active", "turn_off")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _state(hass, "switch.front_active") == "off"
    assert subentry_of(entry, "AAA111").data[const.DEV_ACTIVE] is False


async def test_a_change_after_an_active_toggle_still_reloads_only_once(hass, fetch):
    # The toggle itself must not be mistaken, later, for a change to reload for.
    entry = await _loaded(hass, FRONT, BACK)
    await _switch(hass, "switch.front_active", "turn_off")
    await _switch(hass, "switch.back_active", "turn_off")
    await _switch(hass, "switch.back_active", "turn_on")
    assert fetch.await_count == 1

    hass.config_entries.async_update_entry(
        entry, options={const.CONF_SCAN_INTERVAL: 30}
    )
    await hass.async_block_till_done()

    assert fetch.await_count == 2
    assert entry.runtime_data.update_interval == timedelta(minutes=30)
    assert _state(hass, "switch.front_active") == "off"

    await _switch(hass, "switch.front_active", "turn_on")
    assert fetch.await_count == 2


async def test_a_change_made_during_setup_is_applied(hass, fetch):
    # The first poll takes a moment. Settings saved meanwhile must not wait
    # for the next restart.
    entry = probe_entry()
    entry.add_to_hass(hass)
    answer = fetch.side_effect

    async def _save_settings_then_answer(ids, lookback_hours):
        if fetch.await_count == 1:
            hass.config_entries.async_update_entry(
                entry, options={const.CONF_SCAN_INTERVAL: 30}
            )
        return await answer(ids, lookback_hours)

    fetch.side_effect = _save_settings_then_answer
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert fetch.await_count == 2
    assert entry.runtime_data.update_interval == timedelta(minutes=30)


# --- The credential steps reload once too ------------------------------------------


def _reauth_flows(hass):
    return [
        f
        for f in hass.config_entries.flow.async_progress_by_handler(const.DOMAIN)
        if f["context"]["source"] == SOURCE_REAUTH
    ]


async def test_reauth_with_a_new_key_reloads_the_loaded_entry_once(hass, fetch):
    # The entry's update listener reloads on the change; the flow must not
    # reload a second time.
    entry = await _loaded(hass, FRONT)
    result = await entry.start_reauth_flow(hass)
    result = await submit_key(hass, result, '{"type":"new"}')
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[const.CONF_CREDENTIALS_JSON] == '{"type":"new"}'
    assert fetch.await_count == 2
    assert entry.state is ConfigEntryState.LOADED


async def test_reauth_with_an_unchanged_key_still_reloads_the_loaded_entry(hass, fetch):
    # Subentries spec edge case. Polling stops when Google rejects the key
    # (say its service account was disabled). Once that is fixed in Google
    # Cloud the same key works again, and only a reload restarts the polling.
    entry = await _loaded(hass, FRONT)
    fetch.side_effect = GeoDropsAuthError("invalid_grant")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    (flow,) = _reauth_flows(hass)
    polls = fetch.await_count
    fetch.side_effect = None
    fetch.return_value = {1001: fresh_reading()}

    result = await hass.config_entries.flow.async_configure(flow["flow_id"])
    result = await submit_key(hass, result, entry.data[const.CONF_CREDENTIALS_JSON])
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[const.CONF_CREDENTIALS_JSON] == '{"type":"x"}'
    assert fetch.await_count == polls + 1  # reloaded, exactly once
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.last_update_success
    assert _state(hass, "sensor.front_dominant_moisture") == "42.0"


async def test_reauth_loads_an_entry_that_failed_to_set_up(hass, fetch):
    # Such an entry has no update listener: the flow itself has to reload it,
    # once, also when the key is the one already stored.
    entry = probe_entry()
    entry.add_to_hass(hass)
    fetch.side_effect = GeoDropsAuthError("invalid_grant")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    (flow,) = _reauth_flows(hass)
    polls = fetch.await_count
    fetch.side_effect = None
    fetch.return_value = {1001: fresh_reading()}

    result = await hass.config_entries.flow.async_configure(flow["flow_id"])
    result = await submit_key(hass, result, entry.data[const.CONF_CREDENTIALS_JSON])
    await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    assert fetch.await_count == polls + 1
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize(
    ("project", "key"),
    [("other-project", '{"type":"x"}'), ("p", '{"type":"new"}'), ("p", '{"type":"x"}')],
    ids=["new project", "new key", "nothing changed"],
)
async def test_reconfigure_reloads_the_loaded_entry_once(hass, fetch, project, key):
    entry = await _loaded(hass, FRONT)
    result = await entry.start_reconfigure_flow(hass)
    result = await submit_key(hass, result, key, project=project)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert dict(entry.data) == {
        const.CONF_PROJECT_ID: project,
        const.CONF_CREDENTIALS_JSON: key,
    }
    assert entry.unique_id == project
    assert fetch.await_count == 2
    assert entry.state is ConfigEntryState.LOADED
    assert serials(entry) == ["AAA111"]


async def test_reconfigure_reloads_once_when_only_the_unique_id_changes(hass, fetch):
    # The key and project stay as they are, so the update listener sees
    # nothing to reload for; the entry's unique id is brought in line with
    # the project. Reconfigure still reloads, as it does when nothing changes.
    entry = probe_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, unique_id="an-older-id")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert fetch.await_count == 1

    result = await entry.start_reconfigure_flow(hass)
    result = await submit_key(hass, result, '{"type":"x"}', project="p")
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == "p"
    assert fetch.await_count == 2
    assert entry.state is ConfigEntryState.LOADED
