"""The probe subentry flow's forms: Add probe and Rename probe.

The entry here is never set up, so nothing reloads: these tests are about what
the forms accept and store. What happens to a loaded entry when a probe is
added, renamed or deleted is in test_subentries.py.

Adding a probe used to be a step of the options flow. Its tests moved here
with it.
"""

from aiogeodrops import (
    DeviceReading,
    GeoDropsAuthError,
    GeoDropsConnectionError,
    GeoDropsCredentialsError,
)
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.geodrops import const
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from tests.common import (
    BACK,
    FRONT,
    SUBENTRY_TYPE,
    FakeGeoDropsClient,
    load_strings,
    patch_client,
    patch_client_init,
    probe_entry,
    probe_subentry,
    serials,
    subentry_of,
)


def _reading(device_id=1002):
    return DeviceReading(
        device_id=device_id,
        sync_delay_hours=1.0,
        moisture_index=2,
        moisture_pct=30.0,
        moisture_d1=30.0,
        moisture_d2=30.0,
        moisture_d3=30.0,
        temp_surface=20.0,
        temp_d1=20.0,
        temp_d2=20.0,
        temp_d3=20.0,
        battery_pct=80.0,
        sun_7d=5.0,
        qcn_d1=2,
        qcn_d2=2,
        qcn_d3=2,
    )


def _known_probe():
    return patch_client("lookup_serial", return_value=_reading())


async def _open_add(hass, options=None, probes=(FRONT,)):
    """Press "Add probe" on an entry that already has the probe Front."""
    entry = probe_entry(*probes, options=options)
    entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE), context={"source": SOURCE_USER}
    )
    return entry, result


async def _submit(hass, result, serial="BBB222", name="Back", **extra):
    return await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {const.DEV_SERIAL: serial, const.DEV_NAME: name, **extra},
    )


async def _open_rename(hass, *probes):
    """Choose "Rename probe" on the first of the entry's probes."""
    entry = probe_entry(*probes)
    entry.add_to_hass(hass)
    subentry = next(iter(entry.subentries.values()))
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": subentry.subentry_id},
    )
    return entry, subentry, result


async def _rename(hass, result, name):
    return await hass.config_entries.subentries.async_configure(
        result["flow_id"], {const.DEV_NAME: name}
    )


async def _assert_add_recovers(hass, entry, result):
    """After an add-probe error, a known serial is still added."""
    with _known_probe():
        result = await _submit(hass, result, serial="CCC333", name="Side")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert serials(entry) == ["AAA111", "CCC333"]


# --- Add probe -------------------------------------------------------------------


async def test_the_integration_offers_add_probe_and_rename_probe(hass):
    # Subentries spec criteria 1 and 5: Home Assistant shows the "Add probe"
    # button and a probe's "Rename probe" menu entry from this.
    entry = probe_entry()
    entry.add_to_hass(hass)
    assert entry.supported_subentry_types == {
        SUBENTRY_TYPE: {"supports_reconfigure": True}
    }


async def test_add_form_asks_for_serial_name_and_optional_area(hass):
    # Subentries spec criterion 1: the same three fields as before.
    _, result = await _open_add(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}
    required = {str(f): f.__class__.__name__ for f in result["data_schema"].schema}
    assert required == {
        const.DEV_SERIAL: "Required",
        const.DEV_NAME: "Required",
        const.DEV_AREA: "Optional",
    }


async def test_add_probe_stores_it_as_a_subentry(hass):
    # Subentries spec criteria 1 and 3: the name is the subentry's title, the
    # trimmed, upper-cased serial its unique id, and nothing but the GeoDrops
    # device id goes in its data.
    entry, result = await _open_add(hass)
    with _known_probe() as lookup:
        result = await _submit(hass, result, serial=" bbb222 ")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    lookup.assert_awaited_once_with("BBB222", const.DEFAULT_LOOKBACK_HOURS)
    assert FakeGeoDropsClient.created[0] == ("p", '{"type":"x"}')  # the stored key
    assert serials(entry) == ["AAA111", "BBB222"]
    added = subentry_of(entry, "BBB222")
    assert added.subentry_type == SUBENTRY_TYPE
    assert added.title == "Back"
    assert dict(added.data) == {const.DEV_ID: 1002}
    # The first probe is as it was, and nothing went into the options.
    assert dict(subentry_of(entry, "AAA111").data) == {const.DEV_ID: 1001}
    assert const.CONF_DEVICES not in entry.options


async def test_add_probe_saves_the_area(hass):
    entry, result = await _open_add(hass)
    with _known_probe():
        await _submit(hass, result, **{const.DEV_AREA: "garden"})
    assert dict(subentry_of(entry, "BBB222").data) == {
        const.DEV_ID: 1002,
        const.DEV_AREA: "garden",
    }


async def test_add_duplicate_serial_is_rejected_without_a_query(hass):
    # Subentries spec criterion 3: compared after trimming and upper-casing.
    entry, result = await _open_add(hass)
    result = await _submit(hass, result, serial=" aaa111", name="Again")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "duplicate_device"}
    assert FakeGeoDropsClient.created == []
    assert serials(entry) == ["AAA111"]
    await _assert_add_recovers(hass, entry, result)


@pytest.mark.parametrize(
    ("exc", "error"),
    [
        (GeoDropsConnectionError("503"), "cannot_connect"),
        (GeoDropsAuthError("invalid_grant"), "invalid_auth"),
        (RuntimeError("bug"), "unknown"),
    ],
)
async def test_add_probe_lookup_errors(hass, exc, error):
    # Subentries spec edge case: today's messages, and nothing is added.
    entry, result = await _open_add(hass)
    with patch_client("lookup_serial", side_effect=exc):
        result = await _submit(hass, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": error}
    assert serials(entry) == ["AAA111"]
    await _assert_add_recovers(hass, entry, result)


async def test_add_probe_with_unparseable_stored_key(hass):
    # Subentries spec edge case.
    entry, result = await _open_add(hass)
    with patch_client_init(GeoDropsCredentialsError("bad")):
        result = await _submit(hass, result)
    assert result["errors"] == {"base": "invalid_credentials"}
    assert serials(entry) == ["AAA111"]


async def test_unexpected_lookup_error_is_logged_without_the_serial(hass, caplog):
    _, result = await _open_add(hass)
    with patch_client("lookup_serial", side_effect=RuntimeError("bug")):
        await _submit(hass, result, serial="ZQX987")
    (logged,) = [r for r in caplog.records if r.levelname == "ERROR"]
    assert "looking up" in logged.getMessage()
    assert "ZQX987" not in logged.getMessage()


async def test_add_probe_searches_the_configured_lookback(hass):
    # Subentries spec criterion 2.
    _, result = await _open_add(hass, options={const.CONF_LOOKBACK_HOURS: 72})
    with _known_probe() as lookup:
        await _submit(hass, result)
    lookup.assert_awaited_once_with("BBB222", 72)


async def test_add_probe_search_widens_to_7_days_when_not_found(hass):
    # Subentries spec criterion 2: the configured lookback, then the last 7 days.
    entry, result = await _open_add(hass, options={const.CONF_LOOKBACK_HOURS: 72})
    with patch_client("lookup_serial", side_effect=[None, _reading()]) as lookup:
        result = await _submit(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [c.args for c in lookup.await_args_list] == [
        ("BBB222", 72),
        ("BBB222", const.MAX_LOOKBACK_HOURS),
    ]
    assert serials(entry) == ["AAA111", "BBB222"]


async def test_add_probe_not_found_in_7_days_shows_the_error(hass):
    # Subentries spec criterion 2: nothing found, nothing added.
    entry, result = await _open_add(hass)
    with patch_client("lookup_serial", return_value=None) as lookup:
        result = await _submit(hass, result)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "device_not_found"}
    assert lookup.await_count == 2
    assert serials(entry) == ["AAA111"]
    await _assert_add_recovers(hass, entry, result)


async def test_add_probe_already_searching_7_days_queries_once(hass):
    # A lookback that is already the longest has no wider search to fall back to.
    _, result = await _open_add(
        hass, options={const.CONF_LOOKBACK_HOURS: const.MAX_LOOKBACK_HOURS}
    )
    with patch_client("lookup_serial", return_value=None) as lookup:
        result = await _submit(hass, result)
    assert result["errors"] == {"base": "device_not_found"}
    lookup.assert_awaited_once_with("BBB222", const.MAX_LOOKBACK_HOURS)


async def test_add_probe_trims_the_name(hass):
    entry, result = await _open_add(hass)
    with _known_probe():
        result = await _submit(hass, result, name="  Back ")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert subentry_of(entry, "BBB222").title == "Back"


@pytest.mark.parametrize("blank", ["", "   "])
async def test_add_probe_rejects_a_blank_name_without_a_query(hass, blank):
    # A probe without a name would be a row with no title, and its device
    # would be named after the integration. The same error as on rename.
    entry, result = await _open_add(hass)
    with _known_probe() as lookup:
        result = await _submit(hass, result, name=blank)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {const.DEV_NAME: "name_required"}
    lookup.assert_not_awaited()
    assert FakeGeoDropsClient.created == []
    assert serials(entry) == ["AAA111"]
    assert "name_required" in load_strings()["config_subentries"]["probe"]["error"]
    await _assert_add_recovers(hass, entry, result)


# --- Rename probe ----------------------------------------------------------------


async def test_rename_form_is_filled_with_the_current_name(hass):
    # Subentries spec criterion 5.
    _, _, result = await _open_rename(hass, FRONT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    (field,) = result["data_schema"].schema
    assert str(field) == const.DEV_NAME
    assert field.default() == "Front"


async def test_rename_changes_the_title_and_nothing_else(hass):
    # Subentries spec criteria 5 and 7: the serial, the GeoDrops device id, the
    # area and the Active flag are untouched.
    stored = {**FRONT, "area_id": "garden", "active": False}
    entry, subentry, result = await _open_rename(hass, stored)
    result = await _rename(hass, result, "  Lawn ")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    (renamed,) = entry.subentries.values()
    assert renamed.subentry_id == subentry.subentry_id
    assert renamed.title == "Lawn"
    assert renamed.unique_id == "AAA111"
    assert dict(renamed.data) == {
        const.DEV_ID: 1001,
        const.DEV_AREA: "garden",
        const.DEV_ACTIVE: False,
    }


@pytest.mark.parametrize("blank", ["", "   "])
async def test_rename_rejects_a_blank_name(hass, blank):
    # Subentries spec criterion 5.
    entry, subentry, result = await _open_rename(hass, FRONT)
    result = await _rename(hass, result, blank)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["errors"]
    # Whatever the error is called, the form has its text.
    known = load_strings()["config_subentries"][SUBENTRY_TYPE]["error"]
    assert set(result["errors"].values()) <= set(known)
    assert entry.subentries[subentry.subentry_id].title == "Front"

    result = await _rename(hass, result, "Lawn")
    assert result["type"] is FlowResultType.ABORT
    assert entry.subentries[subentry.subentry_id].title == "Lawn"


async def test_rename_only_touches_the_chosen_probe(hass):
    back = {"serial": "BBB222", "device_id": 1002, "name": "Back"}
    entry, _, result = await _open_rename(hass, FRONT, back)
    await _rename(hass, result, "Lawn")
    assert [s.title for s in entry.subentries.values()] == ["Lawn", "Back"]


async def test_rename_and_add_use_the_same_blank_name_error(hass):
    _, _, result = await _open_rename(hass, FRONT)
    result = await _rename(hass, result, " ")
    assert result["errors"] == {const.DEV_NAME: "name_required"}


# --- An entry that has not finished upgrading ---------------------------------------


def _half_migrated_entry(hass):
    """Return a version 1 entry whose upgrade failed after Front got its subentry.

    Its probes are still in the options, which the next start migrates from.
    """
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id="p",
        version=1,
        minor_version=3,
        data={const.CONF_PROJECT_ID: "p", const.CONF_CREDENTIALS_JSON: '{"type":"x"}'},
        options={const.CONF_DEVICES: [dict(FRONT), {**BACK, "active": False}]},
        subentries_data=[probe_subentry(FRONT)],
    )
    entry.add_to_hass(hass)
    return entry


async def test_add_probe_waits_for_the_upgrade_to_finish(hass):
    # A probe added now would win over its record in the options, which the
    # next start still migrates from, and lose that record's name and Active
    # flag.
    entry = _half_migrated_entry(hass)
    with _known_probe() as lookup:
        result = await hass.config_entries.subentries.async_init(
            (entry.entry_id, SUBENTRY_TYPE), context={"source": SOURCE_USER}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_migrated"
    lookup.assert_not_awaited()
    assert serials(entry) == ["AAA111"]
    assert load_strings()["config_subentries"]["probe"]["abort"]["not_migrated"]


async def test_rename_waits_for_the_upgrade_to_finish(hass):
    entry = _half_migrated_entry(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_TYPE),
        context={
            "source": SOURCE_RECONFIGURE,
            "subentry_id": subentry_of(entry, "AAA111").subentry_id,
        },
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_migrated"
    assert subentry_of(entry, "AAA111").title == "Front"
