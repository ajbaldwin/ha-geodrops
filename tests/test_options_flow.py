"""The options flow: Advanced Options, and nothing else.

Adding and removing probes used to be here too. Probes are config subentries
now: see test_subentry_flow.py (add, rename) and test_subentries.py (delete).
"""

import pytest

from custom_components.geodrops import const
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from tests.common import FakeGeoDropsClient, load_strings, probe_entry, serials


@pytest.fixture(autouse=True)
async def _unload_reloaded_entries(hass):
    """Saving options reloads the entry; unload it so no coordinator timer lingers."""
    yield
    await hass.async_block_till_done()
    for entry in hass.config_entries.async_entries(const.DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            await hass.config_entries.async_unload(entry.entry_id)


async def _open(hass, options=None):
    """Open Configure on an entry with one probe."""
    entry = probe_entry(options=options)
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    # Subentries spec criterion 8: the Advanced Options form, not a menu.
    assert result["type"] is FlowResultType.FORM
    return entry, result


async def test_configure_opens_advanced_options_directly(hass):
    # Subentries spec criterion 8: no menu, and no way to add or remove a
    # probe from here.
    _, result = await _open(hass)
    assert result["type"] is FlowResultType.FORM
    assert {str(field) for field in result["data_schema"].schema} == set(_GOOD_SETTINGS)
    strings = load_strings()["options"]
    # The form shown has its strings, and they are all the options flow has.
    assert set(strings["step"]) == {result["step_id"]}
    assert set(strings["step"][result["step_id"]]["data"]) == set(_GOOD_SETTINGS)
    assert "abort" not in strings


async def test_saving_advanced_options_reloads_once(hass):
    # Subentries spec criterion 8.
    entry, result = await _open(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(FakeGeoDropsClient.created) == 1
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_GOOD_SETTINGS, const.CONF_SCAN_INTERVAL: 30}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(FakeGeoDropsClient.created) == 2
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.update_interval.total_seconds() == 30 * 60


async def test_saving_unchanged_advanced_options_does_not_reload(hass):
    entry, result = await _open(hass, options=_GOOD_SETTINGS)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.config_entries.options.async_configure(result["flow_id"], _GOOD_SETTINGS)
    await hass.async_block_till_done()
    assert len(FakeGeoDropsClient.created) == 1


async def test_settings_updates_interval(hass):
    entry, result = await _open(hass)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            const.CONF_SCAN_INTERVAL: 30,
            const.CONF_LOOKBACK_HOURS: 12,
            const.CONF_WARN_HOURS: 6,
            const.CONF_SKIP_HOURS: 12,
            const.CONF_EXPIRE_MINUTES: 45,
        },
    )
    assert entry.options[const.CONF_SCAN_INTERVAL] == 30
    # a form without the offline alert (an older frontend) still saves its default
    assert entry.options[const.CONF_ALERT_HOURS] == const.DEFAULT_ALERT_HOURS == 24
    assert serials(entry) == ["AAA111"]  # the probe is untouched
    assert const.CONF_DEVICES not in entry.options


_GOOD_SETTINGS = {
    const.CONF_SCAN_INTERVAL: 20,
    const.CONF_LOOKBACK_HOURS: 12,
    const.CONF_WARN_HOURS: 6,
    const.CONF_SKIP_HOURS: 12,
    const.CONF_EXPIRE_MINUTES: 80,
    const.CONF_ALERT_HOURS: 24,
}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        (const.CONF_SCAN_INTERVAL, 0),  # would query BigQuery back-to-back
        (const.CONF_SCAN_INTERVAL, 4),
        (const.CONF_LOOKBACK_HOURS, -5),
        (const.CONF_LOOKBACK_HOURS, 0),
        (const.CONF_WARN_HOURS, 0),
        (const.CONF_SKIP_HOURS, 0),
        (const.CONF_EXPIRE_MINUTES, 0),
        (const.CONF_ALERT_HOURS, 0),
        (const.CONF_ALERT_HOURS, 169),
    ],
)
async def test_settings_reject_out_of_range_values(hass, key, value):
    entry, result = await _open(hass)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**_GOOD_SETTINGS, key: value}
        )
    assert key not in entry.options


async def _assert_settings_recover(hass, entry, result):
    """After a rejected save, valid settings are accepted and stored."""
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _GOOD_SETTINGS
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert {k: entry.options[k] for k in _GOOD_SETTINGS} == _GOOD_SETTINGS


async def test_settings_reject_warn_above_skip(hass):
    entry, result = await _open(hass)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_GOOD_SETTINGS, const.CONF_WARN_HOURS: 13}
    )
    assert result["errors"] == {const.CONF_WARN_HOURS: "warn_above_skip"}
    assert const.CONF_WARN_HOURS not in entry.options
    await _assert_settings_recover(hass, entry, result)


async def test_settings_reject_expire_not_longer_than_poll(hass):
    # sensors would go unavailable between every pair of polls
    entry, result = await _open(hass)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**_GOOD_SETTINGS, const.CONF_SCAN_INTERVAL: 30, const.CONF_EXPIRE_MINUTES: 30},
    )
    assert result["errors"] == {const.CONF_EXPIRE_MINUTES: "expire_below_interval"}
    assert const.CONF_EXPIRE_MINUTES not in entry.options
    await _assert_settings_recover(hass, entry, result)


async def test_settings_rejected_form_keeps_what_was_typed(hass):
    _, result = await _open(hass)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_GOOD_SETTINGS, const.CONF_WARN_HOURS: 13}
    )
    defaults = {str(k): k.default() for k in result["data_schema"].schema}
    assert defaults[const.CONF_WARN_HOURS] == 13
