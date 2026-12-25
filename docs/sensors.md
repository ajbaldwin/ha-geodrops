# Sensors, states and automations

Each probe is one Home Assistant device with 27 sensors and an **Active**
switch. For setup, see the [README](../README.md).

- [Sensor list](#sensor-list)
- [When a sensor has no value](#when-a-sensor-has-no-value)
- [Battery warning](#battery-warning)
- [States for automations](#states-for-automations)
- [Action codes](#action-codes)
- [Automation examples](#automation-examples)

## Sensor list

Sensors marked **off** are disabled by default on newly added probes. Enable
them from the device page. Sensors marked **D** are diagnostic: they are listed
under *Diagnostic* on the device page and left off auto-generated dashboards.

### Moisture

| Sensor | What it shows | Notes |
| --- | --- | --- |
| Dominant Moisture | Overall moisture (%), the headline value | |
| Moisture State | Dry, Dry+, Moist, Moist+, Wet or Wet+ | |
| Moisture Depth 1, 2 and 3 | Moisture (%) at each depth | |
| Reading Quality | GeoDrops' overall rating of the reading: Bad, Poor, Good or Training | D |
| Reading Quality Depth 1, 2 and 3 | The same rating at each depth | D |

The Reading Quality sensors tell you, and your automations, whether a moisture
reading can be trusted.

### Temperature and sun

| Sensor | What it shows | Notes |
| --- | --- | --- |
| Surface Temperature | Soil surface temperature (°C) | |
| Temperature Depth 1, 2 and 3 | Soil temperature (°C) at each depth | |
| Avg. 7-Day Sun | Average sun exposure over the last 7 days (hours) | off |

### Watering

| Sensor | What it shows | Notes |
| --- | --- | --- |
| Last Detected Watering | When GeoDrops last detected a watering | |
| Watering Confidence | How sure GeoDrops is about that watering (%) | D |

Both keep the last watering seen, across restarts and while the probe is
offline. They are `unknown` until a poll finds one. A watering that happens
during a Home Assistant outage longer than the lookback window is missed.

### Probe health

| Sensor | What it shows | Notes |
| --- | --- | --- |
| Probe Health | What the probe needs: OK, Calibrating, Max Moisture Required, Recalibration Due, Hardware Check or Error | D |
| Next Action Codes | GeoDrops' raw [action codes](#action-codes) | D, off |
| Max Moisture Calibration | Problem when the max-moisture (deep water) test must be run in the GeoDrops app. Moisture is `unknown` until you do. Also raises a repair | D, binary |
| Max Moisture Recalibration | Problem when that test is due again, 75 days after the last one. Moisture keeps reporting at reduced quality. Also raises a repair | D, off, binary |
| Hardware Status | Problem when GeoDrops asks for a hardware check or reports a hardware error | D, off, binary |
| Last Reading | When the probe took its latest reading. Can be up to 30 minutes late, because GeoDrops stamps a reading with the end of its half-hour slot | D |
| Signal Strength | The probe's radio signal (dBm) | D, off |
| Cloud Upload Delay | The upload delay GeoDrops reports for the latest reading (hours), usually about 1. For the age of the data, use Last Reading | D, off |

### Battery

| Sensor | What it shows | Notes |
| --- | --- | --- |
| Battery Status | Low when the batteries need replacing soon. See [Battery warning](#battery-warning) | D, binary |
| Battery | The level GeoDrops reports (%). It can mislead | D |
| Battery Voltage | Battery voltage (mV) | D, off |

## When a sensor has no value

**`unknown`** means GeoDrops didn't report that value, or reported an
impossible one. It never shows as 0. Moisture sensors are also `unknown` while
a new probe is in its training period.

**`unavailable`** means one of these:

- The probe's **Active** switch is off.
- Its latest reading is older than **Mark unavailable after**.
- No poll has returned data for it within **Expire after**.

Last Reading is the exception: it keeps showing when the probe last reported,
across restarts. The two watering sensors also keep their last value while a
probe is silent, but not while its Active switch is off.

The two limits are in the [Advanced Options](settings.md#advanced-options).

## Battery warning

Use **Battery Status** rather than the battery percentage. GeoDrops'
percentage runs from 4.0 V (0 %) to about 6.57 V (100 %), but probes run on
packs whose voltages differ by more than 2 V. A full low-voltage pack can read
10 to 30 %, and a high-voltage pack can read 100 % until shortly before it
dies.

Battery Status looks at how fast each probe's own voltage is falling, using
the last 14 days of readings:

| Warning | When | What you see |
| --- | --- | --- |
| Replace soon | Fell 10 mV a day or more over the last week, and is below 5.4 V | Battery Status is Low |
| Replace now | Fell 20 mV a day or more over the last week, or is below 4.4 V | Battery Status is Low, plus a repair. Expect the probe to stop within days |

Normal drain is about 4 mV a day.

- Fresh batteries clear the warning within about two days.
- A drained pack's voltage can climb back for a few days when it rests. Replace
  now stays on until the voltage is back above where the fall began.
- Battery Status is `unknown` until a probe has about 10 days of readings,
  unless its voltage is already below 4.4 V.
- Some batteries give no warning. In two months of data from 166 probes, 8
  batteries ran out, and 6 of those showed Replace soon at least a week before
  they collapsed. The "has stopped reporting" repair covers the rest.

## States for automations

Automations, templates and scripts compare against the raw state, not the
label shown in the UI:

| Sensor | Raw states (UI label) |
| --- | --- |
| Moisture State | `dry` (Dry), `dry_plus` (Dry+), `moist` (Moist), `moist_plus` (Moist+), `wet` (Wet), `wet_plus` (Wet+) |
| Reading Quality, Reading Quality Depth 1, 2 and 3 | `bad` (Bad), `poor` (Poor), `good` (Good), `training` (Training) |
| Probe Health | `ok` (OK), `calibrating` (Calibrating), `max_moisture_required` (Max Moisture Required), `recalibration_due` (Recalibration Due), `hardware_check` (Hardware Check), `error` (Error) |

A value GeoDrops doesn't classify is `unknown`.

## Action codes

Probe Health shows the most urgent of a probe's codes, in this order: Error,
Hardware Check, Recalibration Due, Max Moisture Required, Calibrating. Any
other code leaves it at OK, and shows only in Next Action Codes.

These are notes, not problems. Digits at the end name the depths:

| Code | Meaning |
| --- | --- |
| `DW_M_LOW` | One depth reads lower than the others, even in wet soil |
| `LAX_M_EVA` | Evaporation lag |
| `CHK_M_LOW` | Very low moisture at that depth. Usually dry soil, and clears once watered. A brief one just before a hardware error is a GeoDrops glitch |
| `MEM_DW_BAD` | The max-moisture test didn't take at that depth. If it must be rerun, you also get the repair |

GeoDrops doesn't document these codes. The meanings come from comparing them
with readings across GeoDrops' probes.

## Automation examples

These use a probe named "Front". Replace `front` in the entity ids with your
probe's name.

**Only water when the soil is dry** (a condition for an existing irrigation
automation):

```yaml
conditions:
  - condition: state
    entity_id: sensor.front_moisture_state
    state: ["dry", "dry_plus"]
```

**Get told when the batteries need replacing:**

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.front_battery_status
    to: "on"
actions:
  - action: notify.notify
    data:
      message: "Replace the batteries in GeoDrops probe Front soon."
```

**Warn about near-freezing soil:**

```yaml
triggers:
  - trigger: numeric_state
    entity_id: sensor.front_surface_temperature
    below: 2
actions:
  - action: notify.notify
    data:
      message: "Soil surface at the Front probe is {{ states('sensor.front_surface_temperature') }} °C."
```
