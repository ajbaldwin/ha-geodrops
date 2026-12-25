# Probes, settings and polling

Everything here starts from the integration's page: **Settings → Devices &
services → GeoDrops**. For setup, see the [README](../README.md).

- [Add, rename or remove a probe](#add-rename-or-remove-a-probe)
- [Take a probe out of service](#take-a-probe-out-of-service)
- [Advanced Options](#advanced-options)
- [Polling and cost](#polling-and-cost)
- [How fresh the data is](#how-fresh-the-data-is)
- [Upgrading and going back](#upgrading-and-going-back)

## Add, rename or remove a probe

Each probe has its own row on the integration's page. Each change here reloads
the integration.

| To | Do this | What happens |
| --- | --- | --- |
| Add | Choose **Add probe**. Enter its serial, a name and, if you like, an area | The probe must have reported in the last 7 days |
| Rename | Open the probe's ⋮ menu and choose **Rename probe** | The device and entities take the new name. Entity ids, history, area and the Active switch stay. A name you gave the device on its own page takes priority |
| Remove | Open the probe's ⋮ menu and choose **Delete**, or choose **Delete** on its device page | Its device, entities and repairs are removed, and it is no longer polled |

## Take a probe out of service

**For the winter, or until new batteries arrive:** turn off the probe's
**Active** switch (device page, under *Configuration*). While it is off:

- The probe raises no repairs, logs no warnings, and doesn't count toward
  "GeoDrops data is delayed".
- Its sensors are unavailable, so automations stop using them.
- **Last Reading** stays live, so you can see when the probe is reporting again.

The switch stays off, across restarts, until you turn it back on.

**To stop polling it too:** disable its device (device page → ⋮ → **Disable**).
When you enable it again, it comes back after a short delay.

## Advanced Options

Choose **Configure** on the integration's page. Saving reloads the integration.
The defaults suit most people.

| Option | Default | Allowed | What it does |
| --- | --- | --- | --- |
| Poll interval (minutes) | 20 | 5 to 1440 | How often to query BigQuery |
| BigQuery lookback (hours) | 12 | 1 to 168 | How far back each poll looks for a probe's latest reading. A probe with nothing in this window keeps its last reading until "Expire after" |
| Warn after (hours) | 12 | 1 to 168, at most "Mark unavailable after" | Logs one warning when a probe's data gets older than this, and a note when it reports again |
| Mark unavailable after (hours) | 12 | 1 to 168 | Makes a probe's sensors unavailable once its latest reading is older than this |
| Expire after (minutes) | 80 | 5 to 10080, longer than the poll interval | Also makes them unavailable if no poll has returned the probe's data for this long, for example during a Google outage |
| Offline alert after (hours) | 24 | 1 to 168 | Shows a repair once a probe's latest reading is older than this. If two or more active probes are that old and none is reporting, shows one "GeoDrops data is delayed" repair instead |

## Polling and cost

Each poll is one BigQuery query that covers every probe. Twice a day, one more
query fetches 14 days of battery voltage for the
[battery warning](sensors.md#battery-warning).

With a typical handful of probes, this stays well within BigQuery's free tier
(1 TiB a month). To cap the cost anyway, see
[Limit what a key can cost](google-key.md#limit-what-a-key-can-cost).

## How fresh the data is

- A probe takes a reading every 30 minutes. To save battery, it uploads only
  when moisture changes noticeably, or 3 hours after its last upload.
- GeoDrops adds new uploads to its table once an hour.
- So a healthy probe on steady soil can show a value up to about 5 hours old. A
  latest reading older than 6 hours means the probe isn't reporting.

Twice a day GeoDrops reprocesses its data, and its table is empty for about 20
minutes. Probes keep their last reading meanwhile. This can also adjust past
values, so a sensor can change without a new reading, and Home Assistant's
history can differ slightly from the GeoDrops app.

## Upgrading and going back

Older releases listed probes under **Configure**. After you upgrade, each probe
gets its own row and keeps its device, entities, entity ids, history and Active
state. You don't need to do anything.

If you then go back to an older release, it can't read your probes. It shows
"Migration error" or loads with no probes, depending on your Home Assistant
version. Your probes and their history are kept and return when you install the
newer release again. Until then, don't add probes. Repairs may appear again,
including ones you had ignored.
