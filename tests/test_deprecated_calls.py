"""The check that fails a test when the integration does something deprecated."""

import logging

import pytest

from tests.deprecated_calls import take_reports


@pytest.mark.parametrize(
    ("logger", "message"),
    [
        (
            "homeassistant.helpers.frame",
            (
                "Detected that custom integration 'geodrops' accesses `X.y`, which is "
                "deprecated. This will stop working in Home Assistant 2027.10.0"
            ),
        ),
        (
            "homeassistant.helpers.x",
            (
                "The deprecated constant X was used from geodrops. It will be removed "
                "in HA Core 2027.10. Use Y instead"
            ),
        ),
        (
            "custom_components.geodrops.sensor",
            "'x' is deprecated. Please rename 'x' to 'y' in 'sensor.py'",
        ),
        (
            "custom_components.geodrops.sensor",
            "Detected code that sets x. This will stop working in Home Assistant 2027.10",
        ),
    ],
)
def test_reports_about_the_integration_are_collected(logger, message):
    logging.getLogger(logger).warning(message)
    assert take_reports() == [message]
    assert take_reports() == []


@pytest.mark.parametrize(
    ("logger", "message"),
    [
        (
            "homeassistant.helpers.frame",
            "Detected that custom integration 'other' accesses `X.y`, which is deprecated",
        ),
        (
            "homeassistant.helpers.x",
            "The deprecated constant X was used from other. Use Y instead",
        ),
        (
            "homeassistant.loader",
            "We found a custom integration geodrops which has not been tested",
        ),
        (
            "custom_components.geodrops.coordinator",
            "Probe Front has not reported for 13.0 hours",
        ),
    ],
)
def test_other_warnings_are_not_collected(logger, message):
    logging.getLogger(logger).warning(message)
    assert take_reports() == []
