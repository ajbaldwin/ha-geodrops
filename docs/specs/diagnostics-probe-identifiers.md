# Keep probe identifiers out of diagnostics and logs

## Problem

Home Assistant adds an integration's repair issues to every diagnostics
download (since 2025.8). An issue's id is always included, and a persistent
issue's placeholders are too. Our per-probe issue ids end in the probe's
serial, and the persistent "has stopped reporting" issue stores the probe's
name and serial as placeholders. So a diagnostics file downloaded while a
probe has an open repair identifies the probe, although the README says
serials and names are removed. The staleness log lines print the serial too,
and the README asks for logs on public issues. A serial is enough to read a
probe's data from GeoDrops' public table.

## Scope

- Per-probe repair issue ids no longer contain the serial.
- The "has stopped reporting" issue no longer stores its placeholders.
- Log lines no longer contain a serial.

Non-goals: the repair texts, and when a repair is raised or cleared, stay as
they are (the Repairs page still shows name and serial; that is the user's own
UI). The two entry-wide issues are unchanged. `ISSUE_KEYS_TO_REDACT` (Home
Assistant 2027.1+) isn't used: after this change no stored issue holds probe
details. No release or CHANGELOG entry in this change.

## Behavior

1. Every per-probe issue id (`max_moisture_required`,
   `max_moisture_recalibration`, `probe_offline`, `battery_replace`) is
   `<key>_<entry id>_<Home Assistant device id>`. No issue id contains a
   serial or a GeoDrops device id.
2. `probe_offline` is created non-persistent. Home Assistant then stores and
   exports only its id.
3. It still survives a restart: when a probe returns no reading after a
   restart and had an offline issue before, the first successful poll shows
   the issue again with the probe's current name, serial and hours. It stays
   hidden while "GeoDrops data is delayed" is showing, as today.
4. Upgrade (entry minor version 3): an existing `probe_offline` issue moves to
   its new id and stays ignored if the user had ignored it. Other old-id
   issues are removed, and the next poll raises them again if still due.
5. A newly added probe gets its repairs during setup, once its device exists,
   not one poll later.
6. The diagnostics download, as Home Assistant assembles it, contains no
   serial, GeoDrops device id, name or area for a probe with open offline,
   battery and max-moisture issues.
7. As before: an inactive, disabled or removed probe drops its issues, and
   removing the entry removes them all, old-id leftovers included.
8. The staleness warning, the "reporting again" note and the config flow's
   unexpected-error line contain no serial. The first two keep the probe's
   name.

## Edge and failure cases

- A probe with no Home Assistant device yet (the first poll after it is added)
  raises nothing in that poll; criterion 5 covers it.
- If setup fails at startup (for example Google is unreachable), an offline
  repair is hidden until the first successful poll. Today it shows at once,
  because Home Assistant restores persistent issues itself.
- Downgrading to an older version removes the new-id issues and raises them
  again under the old ids. A silent probe's offline repair is lost until it
  reports.

## Open questions

1. Making `probe_offline` non-persistent is a change to an earlier design
   choice. The alternative keeps it persistent, drops `{serial}` from its
   text and redacts placeholders from 2027.1; it still exports the name on
   older versions.
2. Log lines keep the probe's name, which diagnostics treat as private. A
   name doesn't give access to data, and the lines are useless without it.
