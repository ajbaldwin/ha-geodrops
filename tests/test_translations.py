import json
from pathlib import Path
import re

from custom_components.geodrops.binary_sensor import BINARY_SENSOR_DESCRIPTIONS
from custom_components.geodrops.sensor import (
    LAST_READING_DESCRIPTION,
    SENSOR_DESCRIPTIONS,
    WATERING_DESCRIPTIONS,
)
from custom_components.geodrops.switch import ACTIVE_DESCRIPTION

ALL_SENSORS = (*SENSOR_DESCRIPTIONS, LAST_READING_DESCRIPTION, *WATERING_DESCRIPTIONS)
ROOT = Path(__file__).parent.parent / "custom_components" / "geodrops"
# hassfest's translation_key_validator: translation keys, state keys and
# icons.json state keys must all look like this
KEY = re.compile(r"^[a-z0-9_-]+$")


def _load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def _sensor_strings():
    return _load("strings.json")["entity"]["sensor"]


def _enum_specs():
    return [s for s in SENSOR_DESCRIPTIONS if s.options]


def test_en_json_matches_strings_json():
    # custom integrations ship translations/en.json as-is (no build step)
    assert _load("translations/en.json") == _load("strings.json")


def test_every_sensor_has_a_translated_name_with_its_placeholders():
    strings = _sensor_strings()
    for spec in ALL_SENSORS:
        name = strings[spec.translation_key]["name"]
        assert set(re.findall(r"{(\w+)}", name)) == set(
            spec.translation_placeholders or {}
        ), spec.key


def test_no_unused_sensor_translations():
    assert set(_sensor_strings()) == {s.translation_key for s in ALL_SENSORS}


def test_every_enum_state_has_a_label_and_an_icon():
    strings, icons = _sensor_strings(), _load("icons.json")["entity"]["sensor"]
    for spec in _enum_specs():
        assert set(strings[spec.translation_key]["state"]) == set(spec.options or []), (
            spec.key
        )
        assert set(icons[spec.translation_key]["state"]) == set(spec.options or []), (
            spec.key
        )


def test_icons_only_reference_real_sensors():
    icons = _load("icons.json")["entity"]["sensor"]
    assert set(icons) <= {s.translation_key for s in ALL_SENSORS}


def test_keys_pass_hassfest_validation():
    keys = []
    for key, entry in _sensor_strings().items():
        keys += [key, *entry.get("state", {})]
    for key, entry in _load("icons.json")["entity"]["sensor"].items():
        keys += [key, *entry.get("state", {})]
    for spec in _enum_specs():
        keys += spec.options
    assert [k for k in keys if not KEY.match(k)] == []


def test_binary_sensor_translations_match_descriptions():
    strings = _load("strings.json")["entity"]["binary_sensor"]
    keys = {d.translation_key for d in BINARY_SENSOR_DESCRIPTIONS}
    assert set(strings) == keys
    assert all(strings[k]["name"] for k in keys)
    assert [k for k in strings if not KEY.match(k)] == []


def test_binary_sensor_icons_only_reference_real_binary_sensors():
    icons = _load("icons.json")["entity"]["binary_sensor"]
    assert set(icons) <= {d.translation_key for d in BINARY_SENSOR_DESCRIPTIONS}


def _flows(strings):
    """Return every flow's strings by name: config, options and each subentry type."""
    return {
        "config": strings["config"],
        "options": strings["options"],
        **{
            f"config_subentries.{subentry_type}": flow
            for subentry_type, flow in strings["config_subentries"].items()
        },
    }


def test_every_flow_field_has_a_description():
    # quality scale config-flow: each field needs a data_description
    # Subentries spec criterion 12: the subentry steps' fields too.
    flows = _flows(_load("strings.json"))
    assert set(flows) == {"config", "options", "config_subentries.probe"}
    missing = [
        f"{flow}.{step}.{field}"
        for flow, strings in flows.items()
        for step, entry in strings["step"].items()
        for field in entry.get("data", {})
        if field not in entry.get("data_description", {})
    ]
    assert missing == []
    # A step with fields the test can't see would pass for the wrong reason.
    assert set(flows["config_subentries.probe"]["step"]["user"]["data"]) == {
        "serial",
        "name",
        "area_id",
    }
    assert set(flows["config_subentries.probe"]["step"]["reconfigure"]["data"]) == {
        "name"
    }


def test_probe_subentry_strings():
    # Subentries spec criterion 12: what Home Assistant needs to show the "Add
    # probe" button, a probe's "Rename probe" menu entry, both forms, their
    # errors and the two ways a flow can end without a form.
    probe = _load("strings.json")["config_subentries"]["probe"]
    assert probe["entry_type"]
    assert set(probe["initiate_flow"]) == {"user", "reconfigure"}
    assert all(probe["initiate_flow"].values())
    assert set(probe["step"]) == {"user", "reconfigure"}
    for step in probe["step"].values():
        assert step["title"]
        assert all(step["data"].values())
        assert all(step["data_description"].values())
    assert set(probe["error"]) >= {
        "cannot_connect",
        "device_not_found",
        "duplicate_device",
        "invalid_auth",
        "invalid_credentials",
        "unknown",
    }
    assert all(probe["error"].values())
    assert set(probe["abort"]) >= {"already_configured", "reconfigure_successful"}
    assert all(probe["abort"].values())
    # hassfest: a custom integration's strings can't refer to other keys.
    assert "[%key:" not in json.dumps(probe)


def test_options_strings_are_only_the_advanced_options():
    # Subentries spec criterion 8: adding and removing probes left the
    # options flow, and their strings with them.
    options = _load("strings.json")["options"]
    assert len(options["step"]) == 1
    assert set(options["error"]) == {"warn_above_skip", "expire_below_interval"}
    assert "abort" not in options
    text = json.dumps(options)
    for gone in ("add_device", "remove_device", "duplicate_device", "no_devices"):
        assert gone not in text


def test_every_credential_step_error_has_text():
    # Spec criterion 13: the errors the credential steps can show (criterion 4
    # and the spec's edge cases) each need text
    errors = _load("strings.json")["config"]["error"]
    expected = {
        "key_required",
        "key_both",
        "project_required",
        "upload_missing",
        "invalid_credentials",
        "invalid_auth",
        "cannot_connect",
        "unknown",
    }
    assert expected - set(errors) == set()
    assert all(errors[key] for key in expected & set(errors))


def test_switch_translations_and_icons_match_descriptions():
    strings = _load("strings.json")["entity"]["switch"]
    icons = _load("icons.json")["entity"]["switch"]
    assert set(strings) == {ACTIVE_DESCRIPTION.translation_key}
    assert strings[ACTIVE_DESCRIPTION.translation_key]["name"]
    assert set(icons) == {ACTIVE_DESCRIPTION.translation_key}
    assert [k for k in [*strings, *icons] if not KEY.match(k)] == []


def test_adding_a_probe_later_describes_the_same_7_day_search():
    # Subentries spec criterion 2: the form says "in the last 7 days" whether
    # the probe is the first or a later one.
    strings = _load("strings.json")
    first, later = strings["config"], strings["config_subentries"]["probe"]
    assert "in the last 7 days" in later["error"]["device_not_found"]
    assert later["error"]["device_not_found"] == first["error"]["device_not_found"]
    assert (
        later["step"]["user"]["data_description"]["serial"]
        == first["step"]["add_device"]["data_description"]["serial"]
    )
