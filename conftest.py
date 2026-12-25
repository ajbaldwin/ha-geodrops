from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from tests.common import FakeGeoDropsClient, fresh_reading, patch_client
from tests.deprecated_calls import take_reports


@pytest.fixture(autouse=True)
def fail_on_deprecated_calls():
    """Fail a test in which Home Assistant reports a deprecated call of ours.

    The first test to run also answers for reports made during imports.
    """
    yield
    assert take_reports() == []


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    fail_on_deprecated_calls, enable_custom_integrations
):
    """Let hass.config_entries.flow discover custom_components/geodrops in tests.

    It asks for fail_on_deprecated_calls first so that one ends last, after
    hass has stopped and unloaded the entries.
    """


@pytest.fixture
def mock_setup_entry():
    """Stub out real component bootstrap for config-flow tests only.

    Not autouse: config-flow tests opt in via
    `pytestmark = pytest.mark.usefixtures("mock_setup_entry")` (see
    tests/test_config_flow.py) so every other test file still exercises the
    real async_setup_entry. Without it, HA sets up each entry a flow creates
    or reloads, which would make flow tests depend on setup. The stub still
    sets runtime_data, which the real async_unload_entry's platforms expect
    at hass teardown (after this patch ends)."""

    async def _setup(hass, entry):
        entry.runtime_data = MagicMock()
        return True

    with patch("custom_components.geodrops.async_setup_entry", side_effect=_setup):
        yield


@pytest.fixture
def entity_registry_enabled_by_default():
    """Create disabled-by-default sensors enabled (HA core's fixture of the same name)."""
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        new_callable=PropertyMock,
        return_value=True,
    ):
        yield


@pytest.fixture(autouse=True)
def fake_geodrops_client():
    """Never talk to Google: every GeoDropsClient the integration makes is a fake."""
    FakeGeoDropsClient.created = []
    with (
        patch("custom_components.geodrops.GeoDropsClient", FakeGeoDropsClient),
        patch(
            "custom_components.geodrops.config_flow.GeoDropsClient", FakeGeoDropsClient
        ),
    ):
        yield FakeGeoDropsClient


@pytest.fixture
def fetch():
    """Answer every poll with a reading for each probe asked for.

    `fetch.readings` overrides a probe's reading by GeoDrops device id; None
    leaves it out of the answer. Each setup of the entry polls exactly once, so
    `fetch.await_count` is how often it was set up: 1 when first loaded, 2
    after one reload.
    """
    readings = {}

    async def _fetch(ids, lookback_hours):
        found = {i: readings.get(i, fresh_reading(i)) for i in ids}
        return {i: r for i, r in found.items() if r is not None}

    with patch_client("fetch_latest", side_effect=_fetch) as mock:
        mock.readings = readings
        yield mock
