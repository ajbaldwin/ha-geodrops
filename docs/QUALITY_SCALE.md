# Quality scale

A self-assessment of the GeoDrops integration against the Home Assistant
[Integration Quality Scale](https://www.home-assistant.io/docs/quality_scale/)
([rule reference](https://developers.home-assistant.io/docs/core/integration-quality-scale/rules))
and the [development guidelines](https://developers.home-assistant.io/docs/development_guidelines/).

Assessed against v0.9.4-beta.2, 2026-12-03. The rules with a hassfest
validator (config-flow, runtime-data, test-before-setup, unique-config-entry,
discovery, reconfiguration-flow and strict-typing) were also checked by running
core's hassfest `quality_scale` plugin on a copy of the integration in a core
checkout. The rest are reviewed by hand.

> The quality scale is only formally awarded to core integrations. For a HACS
> integration this is a self-assessment, but every rule below is applicable
> and is what a core reviewer would check.

## Scorecard

| Tier | Rules | Done | Exempt | To do |
| --- | --- | --- | --- | --- |
| Bronze | 20 | 15 | 5 | 0 |
| Silver | 10 | 9 | 1 | 0 |
| Gold | 21 | 18 | 3 | 0 |
| Platinum | 3 | 3 | 0 | 0 |

Every tier is complete. Readings come through the async
[`aiogeodrops`](https://github.com/ajbaldwin/aiogeodrops) library on Home
Assistant's own HTTP session, the integration passes mypy with core's strict
settings, and CI enforces ruff with core's configuration and 100 % test
coverage. Every tier was first reached in 0.6.0; see [History](#history).

---

## Bronze

| Rule | Status | Notes |
| --- | --- | --- |
| action-setup | Exempt | No integration services. The Active switch's on and off only update the probe's subentry. |
| appropriate-polling | Done | 20 min default, 5 min floor. See [core parity](#core-parity-notes) on the configurable interval. |
| brands | Done | `brand/` icons and logos. |
| common-modules | Done | Coordinator in `coordinator.py`, shared entity base in `entity.py`. |
| config-flow | Done | Every flow field has a `data_description`, checked by `test_every_flow_field_has_a_description`, which covers the config flow, the options flow and the probe subentry flow. |
| config-flow-test-coverage | Done | 100 % covered, the probe subentry flow (add, rename) included; every error test resubmits valid input and finishes the flow. |
| dependency-transparency | Done | [`aiogeodrops`](https://github.com/ajbaldwin/aiogeodrops) is MIT, published to PyPI from public CI with trusted publishing. |
| docs-actions | Exempt | No actions. |
| docs-conditions | Exempt | No conditions. |
| docs-triggers | Exempt | No triggers. |
| docs-high-level-description | Done | README introduction and "What you get". |
| docs-installation-instructions | Done | README "Setup", "Create your Google key" and "Installation". |
| docs-removal-instructions | Done | README "Removing the integration". |
| entity-event-setup | Exempt | Entities subscribe to nothing themselves: they use `CoordinatorEntity` and restore state with `RestoreEntity`. The device-registry listener belongs to the entry and is removed with `entry.async_on_unload`. |
| entity-unique-id | Done | `{serial}_{suffix}`. |
| has-entity-name | Done | |
| runtime-data | Done | `GeoDropsConfigEntry = ConfigEntry[GeoDropsCoordinator]`, used in every entry-typed signature, including `async_get_options_flow`. |
| test-before-configure | Done | `validate_access` runs a real zero-byte query. |
| test-before-setup | Done | `async_config_entry_first_refresh`; bad key raises `ConfigEntryAuthFailed`. |
| unique-config-entry | Done | Unique ID is the GCP project the queries bill to: the key's own project, unless the user types another. |

## Silver

| Rule | Status | Notes |
| --- | --- | --- |
| action-exceptions | Exempt | No integration services. The Active switch's on and off only update the probe's subentry and can't fail. |
| config-entry-unloading | Done | Unloads the platforms and removes the device-registry listener and the entry's update listener. The client uses Home Assistant's shared HTTP session, so there is nothing to close. |
| docs-configuration-parameters | Done | `docs/settings.md` "Advanced Options" table. |
| docs-installation-parameters | Done | The JSON key (uploaded or pasted) and the optional project ID are described in README "Setup" and `docs/google-key.md` "Bill a different project". |
| entity-unavailable | Done | Per-probe `available` from staleness and expiry. |
| integration-owner | Done | `@ajbaldwin`. |
| log-when-unavailable | Done | Coordinator logs failures once; staleness logs once per episode. |
| parallel-updates | Done | `PARALLEL_UPDATES = 0` in `sensor.py`, `binary_sensor.py` and `switch.py`; the coordinator does all fetching. |
| reauthentication-flow | Done | `reauth_confirm`; takes the new key as an upload or pasted, and keeps the entry's project. |
| test-coverage | Done | 100 %, enforced in CI with `--cov-fail-under=100`. |

## Gold

| Rule | Status | Notes |
| --- | --- | --- |
| devices | Done | One device per probe with serial and model. |
| diagnostics | Done | `diagnostics.py`. The key and project id are redacted, including from the last error. Probe serials, GeoDrops device ids, names and areas are redacted too, serials and device ids also from the last error, since the public table can be read with a serial or device id; probes are listed as `probe_1`, `probe_2`, ... in subentry order. A probe's subentry holds its name as the title and its serial as the unique id, so those are redacted as well, and subentry ids are left out. Home Assistant adds the integration's repair issues to the download, so per-probe issue ids end in the probe's Home Assistant device id, not its serial, and no issue that names a probe is persistent (a persistent issue's placeholders are exported too). |
| discovery | Exempt | Cloud data source; nothing to discover on the network. |
| discovery-update-info | Exempt | Same. |
| docs-data-update | Done | `docs/settings.md` "Polling and cost", "How fresh the data is" and "Advanced Options"; `docs/sensors.md` "When a sensor has no value". |
| docs-examples | Done | `docs/sensors.md` "Automation examples". |
| docs-known-limitations | Done | README "Known limitations"; `docs/settings.md` "How fresh the data is". |
| docs-supported-devices | Done | README "Supported devices". |
| docs-supported-functions | Done | README "What you get"; `docs/sensors.md` "Sensor list". |
| docs-troubleshooting | Done | README "Troubleshooting"; the repair issue links to it. |
| docs-use-cases | Done | README "Use cases". |
| dynamic-devices | Exempt | GeoDrops' table is public and shared; there is no per-account device list to watch. Probes are user-declared by serial. |
| entity-category | Done | Battery, Battery Status, Battery Voltage, Signal Strength, Cloud Upload Delay, Last Reading, Reading Quality, Reading Quality Depth 1–3, Probe Health, Next Action Codes, Watering Confidence and the Max Moisture Calibration, Max Moisture Recalibration and Hardware Status binary sensors are diagnostic. The Active switch is a config entity. |
| entity-device-class | Done | Cloud Upload Delay is a duration. Battery Status is a battery binary sensor, so low-battery cards and blueprints find it. Avg. 7-Day Sun is hours per day, a rate, so it has none. |
| entity-disabled-by-default | Done | Battery Voltage, Signal Strength, Cloud Upload Delay, Avg. 7-Day Sun, Next Action Codes, Max Moisture Recalibration and Hardware Status, for newly added probes. Battery Status became enabled by default when it took over the battery warning; a one-time entry migration enables it on existing installs unless the user disabled it. Reading Quality Depth 1–3 stay enabled: irrigation integrations read their states, and a disabled entity has none. |
| entity-translations | Done | |
| exception-translations | Done | `exceptions` in `strings.json`; every raised HA exception uses a translation key. |
| icon-translations | Done | `icons.json` with state icons. |
| reconfiguration-flow | Done | Rotates the key (upload or paste) and/or changes the project. Each probe has a reconfigure step of its own, which renames it. With an update listener registered, neither reloads through Home Assistant's update-and-reload helper: the listener makes the one reload. |
| repair-issues | Done | A non-transient 403 raises an `access_denied` repair, cleared by the next successful poll or on entry removal. A probe whose nextAction has `ATT_DW_NEW` or `DW_RENEW` raises a per-probe `max_moisture_required` or `max_moisture_recalibration` repair, cleared when the code goes, the probe is removed, or the entry is removed. A probe silent past "Offline alert after" raises `probe_offline`, or one entry-wide `data_delayed` when two or more active probes are all silent; a probe whose batteries need replacing now raises `battery_replace`. Each clears when the cause goes, and inactive, disabled or removed probes drop theirs; a deleted probe's go at the next setup, before the poll, which may fail. `probe_offline` survives a restart without being persistent: Home Assistant keeps its id, and the first poll shows it again for a probe that returns no reading. |
| stale-devices | Done | Deleting a probe's subentry removes its device and entities. `async_remove_config_entry_device` lets the device page delete a probe too, and removes its subentry so it doesn't come back. |

## Platinum

| Rule | Status | Notes |
| --- | --- | --- |
| async-dependency | Done | [`aiogeodrops`](https://github.com/ajbaldwin/aiogeodrops): async, aiohttp + PyJWT only. |
| inject-websession | Done | The client uses `async_get_clientsession(hass)`. |
| strict-typing | Done | `aiogeodrops` ships `py.typed` and passes `mypy --strict`. The integration is fully annotated and CI runs mypy with HA core's strict settings (`mypy.ini`). |

---

## Development-guidelines conformance

Not quality-scale rules, but a core reviewer blocks on them. Done:

- `ruff.toml` carries HA core's ruff configuration (2026.2), and CI runs
  `ruff check` and `ruff format --check`. Tests are exempt only from the
  docstring rules.
- Every public module, class and function has a docstring; comments are full
  sentences.
- Log messages don't name the integration; the logger name already does.
- Constants are alphabetical within their groups (`const.py`).
- Imports are at module level and sorted core-style.

## Core parity notes

- **Configurable poll interval.** Core reviewers do not accept a
  scan-interval option; users are pointed to disabling polling and calling
  `homeassistant.update_entity` from an automation. Fine for HACS; drop
  `scan_interval_minutes` only if core submission becomes a goal.
- **`quality_scale.yaml`.** Core tracks rule status in this file next to
  `manifest.json`. Adding one here would keep this document's status tables
  in machine-readable form. Run hassfest locally first to confirm it accepts
  the file for a custom integration. hassfest only runs its `quality_scale`
  plugin for core integrations, so the file would be documentation, not a
  check; the 0.9.4 reassessment ran the plugin on a copy in a core checkout
  instead.
- **`integration_type`.** Core's hassfest requires it in the manifest of an
  integration with a config flow. Custom integrations default to `hub`; set
  `service` if core submission becomes a goal.

## History

| Release | Content |
| --- | --- |
| 0.6.0-beta.4 | Bronze and Silver (#14), Gold (#15) |
| 0.6.0-beta.6 | Platinum: the `aiogeodrops` library (#19), strict typing (#21), development guidelines (#22) |
| 0.6.0 | All of the above, stable |
| 0.7.0 | New probe-health, battery and watering entities, assessed against the same rules |
| 0.9.4-beta.2 | Reassessed against the 0.8 and 0.9 changes; hassfest's validators run on a core copy. Fixed: the options flow's `ConfigEntry` annotation (runtime-data), a missing `data_description` (config-flow), and probe identifiers in diagnostics |
| Unreleased | Probes as config subentries: an "Add probe" button, per-probe rename and delete, and entry version 2 with a migration that moves `options["devices"]` into subentries and keeps every device and entity. The options flow is the Advanced Options only. See `docs/specs/probe-subentries.md` |
