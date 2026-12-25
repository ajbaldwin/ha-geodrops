# GeoDrops for Home Assistant

See your [GeoDrops](https://geodrops.com/) soil probes in Home Assistant:
moisture, soil temperature, battery and probe health. Use them to water only
when the soil is dry, or to get an alert when a bed dries out.

The integration reads your probes' data from GeoDrops' public table in Google
BigQuery, so it needs a Google key of your own. The steps below create one.

**You need:**

- GeoDrops probes that show readings in the GeoDrops app, and their serial
  numbers
- A Google account, for a Google Cloud project and its key file. **This is free
  and doesn't require a credit card.**
- Home Assistant 2026.3 or later

## Setup

1. **Create a Google key file.** See
   [Create your Google key](#create-your-google-key).
2. **Install GeoDrops**, and restart Home Assistant if it asks. Use the
   Marketplace on Home Assistant 2026.11 or later, or HACS on earlier versions
   ([details](https://github.com/ajbaldwin/ha-geodrops#installation)).
3. **Add the integration.** Go to **Settings → Devices & services → Add
   integration** and search for **GeoDrops**.
4. **Upload your key file** and submit. Leave the project id blank.
5. **Add your first probe.** Enter its serial number exactly as the GeoDrops
   app shows it, and give it a name.
6. **Delete the key file** you downloaded. Home Assistant keeps its own copy.

To add more probes, choose **Add probe** on the integration's page.

### Create your Google key

Pick one way. Both give you a JSON key file. **Neither requires a credit card or
a billing account.** You don't need to ask GeoDrops for access.

#### Option 1: paste a script

1. Open [Cloud Shell](https://shell.cloud.google.com/), or a terminal where
   `gcloud` is installed and signed in.
2. Copy the block below and change `my-ha-bigquery` to a project ID of your own.
   A new ID must be unique across all of Google Cloud. To reuse a project, copy
   its ID exactly.
3. Paste the block and run it.

   ```bash
   PROJECT_ID=my-ha-bigquery
   SA_NAME=home-assistant-bigquery
   KEY_FILE=geodrops-key.json
   SA_EMAIL="$SA_NAME@$PROJECT_ID.iam.gserviceaccount.com"

   { gcloud projects describe "$PROJECT_ID" >/dev/null 2>&1 ||
       gcloud projects create "$PROJECT_ID"; } &&
     gcloud services enable iam.googleapis.com bigquery.googleapis.com \
       --project "$PROJECT_ID" &&
     { gcloud iam service-accounts describe "$SA_EMAIL" \
         --project "$PROJECT_ID" >/dev/null 2>&1 ||
       gcloud iam service-accounts create "$SA_NAME" --project "$PROJECT_ID" \
         --display-name "Home Assistant GeoDrops"; } &&
     gcloud projects add-iam-policy-binding "$PROJECT_ID" \
       --member "serviceAccount:$SA_EMAIL" --role roles/bigquery.jobUser \
       --condition=None --quiet >/dev/null &&
     gcloud iam service-accounts keys create "$KEY_FILE" --iam-account "$SA_EMAIL"
   ```

4. In Cloud Shell, run `cloudshell download "$KEY_FILE"` to download the key.
   (On your own computer, it is already in the current folder.)
5. Once setup works, also run `rm "$KEY_FILE"` in Cloud Shell.

The script creates the project and a service account if they don't exist, turns
on the APIs it needs, and allows the account to run BigQuery queries in your
project, nothing else. If it says the service account doesn't exist, wait a
minute and paste it again. Each full run creates another key
([delete old keys](https://github.com/ajbaldwin/ha-geodrops/blob/main/docs/google-key.md#delete-old-keys)).

#### Option 2: click through the console

1. Create a project in the
   [GCP Console](https://console.cloud.google.com/), or pick one you have.
2. Go to **APIs & Services → Library**, search for **BigQuery API**, and choose
   **Enable**.
3. Go to **IAM & Admin → Service Accounts** and choose **Create service
   account**.
4. Give the account the **BigQuery Job User** role on your project. It needs no
   other role.
5. Open the account, then choose **Keys → Add key → Create new key → JSON**. The
   key file downloads.

Prefer screenshots? Follow the
[GeoDrops community guide](https://geodrops.discourse.group/t/integrating-geodrops-soil-moisture-sensors-with-home-assistant/280#p-953-step-by-step-setup-5).

#### Keep the key safe

Home Assistant stores the key unencrypted, and it is included in backups. Anyone
who gets it can run queries in your project. If your project has a billing
account, [set a daily limit](https://github.com/ajbaldwin/ha-geodrops/blob/main/docs/google-key.md#limit-what-a-key-can-cost)
to cap what that could cost.

<!-- ha-marketplace:exclude-start -->
## Installation

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ajbaldwin&repository=ha-geodrops&category=integration)

- **Home Assistant 2026.11 or later:** go to **Settings → Marketplace**, search
  for **GeoDrops**, and select **Install**. If Home Assistant asks for a
  restart, a repair under **Settings → System → Repairs** can do it.
- **Earlier versions:** in HACS, search for **GeoDrops**, download it, then
  restart Home Assistant when prompted.

You don't need to add a custom repository.
<!-- ha-marketplace:exclude-end -->

## What you get

Each probe becomes a device with 27 sensors. The main ones:

| Sensor | What it tells you |
| --- | --- |
| Dominant Moisture | Overall soil moisture (%) |
| Moisture State | Dry, Dry+, Moist, Moist+, Wet or Wet+ |
| Moisture Depth 1, 2 and 3 | Moisture (%) at each depth |
| Surface Temperature and Temperature Depth 1, 2 and 3 | Soil temperature (°C) |
| Last Detected Watering | When GeoDrops last saw a watering |
| Probe Health | Whether the probe needs attention |
| Battery Status | Low when the batteries need replacing soon |
| Last Reading | When the probe took its latest reading |

You also get a repair in Home Assistant when a probe stops reporting, needs
calibrating, or needs new batteries now.

## Known limitations

- **Readings aren't live.** A healthy probe's latest value can be up to about 5
  hours old, because probes save battery by uploading less often.
- **It needs the internet.** Readings come through GeoDrops and Google. There is
  no local connection to the probe.
- **You add probes by serial number.** They can't be discovered, and a probe
  must have reported in the last 7 days.
- **New probes need training.** Moisture shows `unknown` until GeoDrops has
  calibrated the probe.

By default it checks for new readings every 20 minutes. With a typical handful
of probes, that stays well within BigQuery's free tier.

## More information

- [Sensors, states and automation examples](https://github.com/ajbaldwin/ha-geodrops/blob/main/docs/sensors.md)
- [Managing probes, Advanced Options and polling](https://github.com/ajbaldwin/ha-geodrops/blob/main/docs/settings.md)
- [Replacing, protecting and deleting your Google key](https://github.com/ajbaldwin/ha-geodrops/blob/main/docs/google-key.md)
- [Troubleshooting](https://github.com/ajbaldwin/ha-geodrops#troubleshooting)
- [Removing the integration](https://github.com/ajbaldwin/ha-geodrops#removing-the-integration)

<!-- ha-marketplace:exclude-start -->
## Supported devices

Any GeoDrops soil probe whose readings appear in the GeoDrops app. Other brands
aren't supported.

## Use cases

- **Smarter irrigation.** Skip or shorten watering when the soil is already
  moist. For a ready-made scheduler, see the companion project
  [`ha-geodrops-rachio-irrigation`](https://github.com/ajbaldwin/ha-geodrops-rachio-irrigation)
  (optional).
- **Plant and lawn alerts.** Know when a bed dries out or the soil nears frost.
- **Probe upkeep.** Know when a battery runs low or a probe stops reporting.

## Battery warning

Go by **Battery Status**, not the battery percentage, which can read 100 % until
shortly before the batteries die. Battery Status watches how fast the voltage is
falling. It needs about 10 days of readings on a new probe. See
[how it works](https://github.com/ajbaldwin/ha-geodrops/blob/main/docs/sensors.md#battery-warning).

## Troubleshooting

Repairs are under **Settings → System → Repairs**. Each one clears itself once
the problem is fixed.

### During setup

| Message | What to do |
| --- | --- |
| "No readings found for that serial" | Check the serial in the GeoDrops app, and that the probe has reported in the last 7 days |
| "Could not query BigQuery" | See [GeoDrops can't query BigQuery](#geodrops-cant-query-bigquery) |
| "That is not a service-account JSON key" | Use the `.json` file exactly as Google gave it to you. If you pasted it, upload the file instead; pasted text is easily cut short |
| "This key does not name a project" | Enter your GCP project id in the form |

**Google won't create a key.** Work and school accounts can block keys by policy
(`iam.disableServiceAccountKeyCreation`). Use a project under a personal Google
account, or ask your administrator.

### GeoDrops can't query BigQuery

Google refused the query. Check that:

1. The project is right. If you typed in a project id, it must be your own
   project, not GeoDrops'.
2. The BigQuery API is enabled on it.
3. The service account has the **BigQuery Job User** role on it. A new role can
   take a few minutes to work.

GeoDrops keeps retrying. During setup, wait and submit again. If all three are
right, the cause is almost certainly on GeoDrops' side.

### A probe needs its max-moisture calibration, or it has expired

Run the max-moisture (deep water) test from the probe's prompt in the GeoDrops
app. A new probe's moisture stays `unknown` until you do. GeoDrops asks again 75
days after each test. The repair can take a few hours to clear.

### A probe has stopped reporting

Its latest reading is more than 24 hours old (the default). Check in the
GeoDrops app that it is online. Wi-Fi and the battery are the usual causes.

### Replace the batteries

The probe will likely stop reporting within days. After you replace the
batteries, the repair clears within about two days.

### GeoDrops data is delayed

All your probes stopped at once, which usually means a problem at GeoDrops. If
you pulled your probes for the season, turn off their
[**Active** switches](https://github.com/ajbaldwin/ha-geodrops/blob/main/docs/settings.md#take-a-probe-out-of-service).

### GeoDrops asks to re-authenticate

Google stopped accepting the key.
[Give Home Assistant a new one](https://github.com/ajbaldwin/ha-geodrops/blob/main/docs/google-key.md#replace-the-key-or-change-project).

### Sensors are unavailable

1. Check that the probe's **Active** switch is on.
2. Check **Last Reading**. By default, sensors go unavailable when the latest
   reading is over 12 hours old, or when no poll has returned data for 80
   minutes.
3. Check that the probe is reporting in the GeoDrops app.
4. To check Wi-Fi, enable the **Signal Strength** sensor and look at its history.
   Around -80 dBm or lower before the probe went silent points to Wi-Fi.

### Moisture shows `unknown`

The probe is still training, needs its max-moisture test, or GeoDrops didn't
report a value. Temperatures and battery still update.

### Report a problem

1. Go to **Settings → Devices & services → GeoDrops → ⋮** and choose **Enable
   debug logging**.
2. Reproduce the problem, then disable debug logging to download the log.
3. Download diagnostics from the same menu. Your key, project id, and probe
   serials, device ids, names and areas are removed from them.
4. Attach both to an [issue](https://github.com/ajbaldwin/ha-geodrops/issues).

## Beta versions

Betas (`X.Y.Z-beta.N`) come out before each stable release. To get them, turn on
the **Pre-release** switch, which is disabled by default:

1. Find the switch:
   - **Marketplace (2026.11 or later):** go to **Settings → Devices & services →
     Marketplace** and open the *GeoDrops* device.
   - **HACS (earlier versions):** go to **Settings → Devices & services →
     Entities**, search for **Pre-release**, and open the one for *GeoDrops*.
2. Enable the entity, wait about 30 seconds, then turn the switch **on**.

Turn it off to go back to stable releases. You'll get the next stable once it is
newer than your beta.

## Removing the integration

1. Go to **Settings → Devices & services → GeoDrops**, open the ⋮ menu and choose
   **Delete**. This removes every probe and the stored key.
2. Uninstall the code:
   - **Marketplace (2026.11 or later):** open **GeoDrops** under **Settings →
     Marketplace**, choose ⋮ → **Uninstall**, then let the repair restart Home
     Assistant. (**Delete and uninstall** does steps 1 and 2 at once.)
   - **HACS (earlier versions):** open **GeoDrops** in HACS, choose ⋮ →
     **Remove**, then restart Home Assistant.
3. Delete the key in the [GCP Console](https://console.cloud.google.com/) (IAM &
   Admin → Service Accounts → your account → Keys). It stays valid until you do.

To remove one probe, open its ⋮ menu on the integration's page and choose
**Delete**.
<!-- ha-marketplace:exclude-end -->
