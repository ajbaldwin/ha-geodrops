# Spec: probes as config subentries

Status: approved. PR 1 under "Phases" came with this file; PR 2 is still to do.

## Problem

Probes are a list in `entry.options["devices"]`. Adding or removing one means Configure, a menu and a form; a probe cannot be renamed in the integration; and removal is custom code in two places. Home Assistant has a native model for this: one config subentry per probe, with an "Add probe" button, a per-probe menu, and a delete that removes the device and its entities.

## Scope and non-goals

In scope: one subentry per probe; a subentry flow with add and rename; per-probe delete; a one-way migration of existing entries; the options flow reduced to Advanced Options; diagnostics, strings, tests and docs.

Not in scope: the credential steps (`user`, `reauth_confirm`, `reconfigure`), which have their own spec; replacing a probe's serial; discovery; a higher minimum Home Assistant (stays 2026.3.0) or test pin; new dependencies. Entity unique ids (`{serial}_{key}`), device identifiers (`(geodrops, serial)`) and repair issue ids do not change.

Design, checked against the Home Assistant 2026.3.0, 2026.9.4 and 2026.12.3 source:

- **Subentry.** `subentry_type` is `probe`; `title` is the probe's name; `unique_id` is the serial (Home Assistant rejects a second subentry with the same one); `data` holds `device_id` (GeoDrops' numeric id), optional `area_id` (used only when the device is first created) and `active: false` while out of service. Name and serial are stored nowhere else.
- **Entry version 1.3 → 2.3.** Major, because older releases cannot read the layout. The minor stays 3 so that the migration steps in older releases have nothing to do if one is ever loaded against a version 2 entry.
- **Reloads.** Home Assistant does not reload an entry when a subentry is added, changed or deleted. As in the three core integrations that use subentries, an update listener does it. Ours reloads unless the only change is a probe's `active` flag. A listener must not be combined with `OptionsFlowWithReload` or `async_update_reload_and_abort`, so the options flow becomes a plain `OptionsFlow`, and the credential steps must leave the reload to the listener when one is registered, and still reload when a re-entered key is unchanged.
- **Entities.** Each platform calls `async_add_entities(..., config_subentry_id=...)` once per probe. The coordinator reads probes from `entry.subentries` each time, so it never holds a stale copy.
- **Linking existing devices and entities** (in the migration, and repeated at every setup, where it normally changes nothing). First `entity_registry.async_update_entity(entity_id, config_subentry_id=...)` for every entity of the entry on the probe's device, disabled ones included. Then the device: `async_update_device(device_id, new_config_subentry_id=...)` where that parameter exists (2026.9.4, 2026.12.3); otherwise two calls, `add_config_entry_id` with `add_config_subentry_id`, then `remove_config_entry_id` with `remove_config_subentry_id=None` (2026.3.0). Devices are found with `dr.async_entries_for_config_entry` and the identifier.
- **Docs.** README "Configuration", "Advanced Options", "Taking a probe out of service", "Known limitations", "Troubleshooting" and "Removing the integration"; `docs/QUALITY_SCALE.md` rows action-setup, action-exceptions, config-flow, config-flow-test-coverage, config-entry-unloading, reconfiguration-flow, repair-issues, stale-devices and diagnostics, with "Possible next step" becoming a History row; the changelog.
- **Phases.** PR 1, small, no migration: every add uses the 7-day fallback (criterion 2), and `async_migrate_entry` returns `False` for an entry newer than it knows; it can ride on the change that brings 1.3. PR 2, released as a beta first: everything else here. Storage, flows and migration only work together, so splitting PR 2 would mean throwaway code.

## Behavior

1. The integration page has an **Add probe** button. Its form asks for serial (for example `AAA111`), name (for example "Front") and optional area, as today. On success the probe appears as its own row with one device, its sensors, binary sensors and Active switch, and the integration reloads once.
2. Adding a probe, first or later, searches the configured lookback and then the last 7 days. If nothing is found the form says "No readings found for that serial in the last 7 days" and nothing is added.
3. The serial is trimmed and upper-cased. A serial already on this entry gives the form error "That serial is already configured".
4. First-time setup is still two steps, credentials then the first probe, and ends with an entry that has one probe.
5. A probe's menu has **Rename probe**, pre-filled with the current name. Saving changes the row, the device's name and the entity names. Entity ids, unique ids, history, area and the Active state do not change. A blank name is rejected.
6. Deleting a probe from its row removes its device, all its entities and its repairs, and it is no longer polled. Other probes are untouched. **Delete** on the device page does the same, and the probe does not come back after a restart.
7. Turning Active off or on does not reload the integration, takes effect at once as today, and survives restarts, renames and the upgrade.
8. **Configure** opens Advanced Options directly; saving reloads once. "Add a probe" and "Remove a probe" are gone from it.
9. After upgrading, with no user action, every probe is a subentry. Each keeps its device (device id, name, a name set by the user, area, labels, disabled state), its entities (entity id, unique id, disabled or hidden state, customisations, history and statistics), its Active state and its repair issue ids. `devices` is gone from the options and the entry is at 2.3.
10. An entry still at 1.1 or 1.2 runs the earlier migration steps first, in the same start.
11. Diagnostics list probes as `probe_1`, `probe_2`, in subentry order. No serial, GeoDrops device id, name or area appears anywhere in the download, including subentry titles and unique ids and the last error. A leftover `devices` option is redacted as today.
12. `strings.json` has a `config_subentries.probe` section (`entry_type`; `initiate_flow.user` and `.reconfigure`; steps `user` and `reconfigure`; `error`; `abort.already_configured` and `.reconfigure_successful`). It equals `translations/en.json`, and every field has a `data_description`; the test for that also covers the subentry steps.

## Edge and failure cases

- **Order of the link calls.** Moving the device first makes Home Assistant delete the probe's entity registry entries: it removes entities left on a subentry their device has left. On 2026.3.0 one call that both adds the subentry and removes `None` deletes the device. The tests assert that the device and every entity registry entry survive.
- **Entity setup must never be what moves the device.** On 2026.3.0 that leaves the device on both the entry and the subentry, so deleting the probe leaves the device behind. From 2026.8 it is deprecated and raises in 2027.8.
- **The migration fails part-way.** The entry stays at 1.3 with its options intact and shows "Migration error". The next start resumes: a probe that already has a subentry is not duplicated, and the options and version are written last, in one update.
- **Home Assistant is killed after saving the entry but before the registries.** The link step at the next setup repairs it.
- **A probe with no device yet** still gets a subentry. Of duplicate serials in the old options, the first wins.
- **Downgrade to an older release.** Home Assistant 2026.9.4 and 2026.12.3 refuse the entry ("Migration error"). 2026.3.0 does not: an older release loads with no probes. Either way nothing is deleted, and upgrading again restores everything.
- **A probe found only by the 7-day search** is added; its sensors are unavailable until it reports within the lookback, as for the first probe today.
- **Lookup errors** when adding (cannot connect, key rejected, key unparseable, unknown) keep today's messages and add nothing.
- **The poll after a delete fails.** The deleted probe's repairs are still gone.
- **The last probe is deleted.** The entry stays, polls nothing, and Add probe still works.
- **Rename outside the flow** (Home Assistant's own subentry title update) behaves like criterion 5. A name the user set on the device page still wins in the UI.
- **Re-authentication with an unchanged key** while the entry is loaded still reloads it.
- **Not verified, so to be tested.** At the 2026.9.4 pin the 2026.3.0 link calls can only run against a mocked registry. Which release between 2026.3 and 2026.9 added `new_config_subentry_id` and the refusal of newer entries is unknown, so the code detects the parameter instead of comparing versions.

## Open questions

1. **Downgrade policy.** Recommend the major bump (2.3). Trade-off: a clean refusal on newer Home Assistant and no half-read data, against no way back except upgrading again or restoring a backup.
2. **First probe.** Recommend keeping step 2 of setup. Trade-off: one more step, against a new entry with nothing on it until the user finds Add probe.
3. **Reconfigure scope.** Recommend rename only for now. Replacing a serial, so a swapped probe keeps its history, needs unique ids and identifiers rewritten and is better as its own change.
4. **Delete on the device page.** Recommend keeping it and removing the subentry there too. Trade-off: two ways to delete, against dropping `async_remove_config_entry_device` and a little code.
5. **Linking repairs to subentries.** Recommend not yet. `config_subentry_id` on issues exists only from 2026.12, so that branch could not run at the test pin, and the integration's own clean-up already covers deletion.
6. **Proving the 2026.3 path.** Recommend a mocked-registry test plus one manual upgrade on a 2026.3 install before the stable release. Trade-off: a second CI job on an older pin would prove it on every change, at the cost of more CI to maintain.
