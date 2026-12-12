# Terrestream Local for Home Assistant

Connect your **Terrestream℠ Indoor Air Quality sensor** to Home Assistant over
local Wi-Fi. See live readings, adjust settings, and create automations—without
an MQTT broker or a Terrestream account.

The latest published version of the custom integration is available from
[GitHub Releases](https://github.com/terrestream/terrestream/releases/latest).
Requires firmware **4.1.0**. [Tested scope and release status →](docs/release-status.md)

```mermaid
flowchart LR
    sensor["Terrestream℠ Indoor Air Quality sensor"] <-->|Local Wi-Fi| ha["Home Assistant"]
    ha --> use["Dashboards & automations"]
```

## Optional Alexa display support

Version 0.1.2 includes a separate [Alexa Matterbridge companion](alexa/README.md)
for an always-on host. The tested Alexa app displays temperature, PM2.5,
humidity, a firmware-derived IAQ category and a VOC compatibility index.
**CO₂ is not available in Alexa in this release.** Humidity appears in the device
summary, but its history tab and spoken humidity queries were not working in
our test. The companion is installed separately; updating through HACS installs
only the HA integration. Read the setup guide before pairing a bridge.

## One device. Six sensors. 12 signals.

Dedicated CO₂ sensing, laser particle detection, and sensing technology from
Sensirion, Bosch and Texas Instruments bring your room's air and conditions into
one device. [Meet the Terrestream℠ Indoor Air Quality sensor →](https://terrestream.com/sensor)

| Air quality & gases | Particles | Room conditions |
|---|---|---|
| <img src="docs/assets/signals/co2.svg" width="32" height="32" alt=""> **CO₂**<br>Carbon dioxide | <img src="docs/assets/signals/particles.svg" width="32" height="32" alt=""> **PM1.0**<br>Particles ≤ 1 µm | <img src="docs/assets/signals/temperature.svg" width="32" height="32" alt=""> **Temperature**<br>Room warmth |
| <img src="docs/assets/signals/voc.svg" width="32" height="32" alt=""> **VOC Index**<br>Organic gas changes | <img src="docs/assets/signals/particles.svg" width="32" height="32" alt=""> **PM2.5**<br>Particles ≤ 2.5 µm | <img src="docs/assets/signals/humidity.svg" width="32" height="32" alt=""> **Humidity**<br>Moisture in the air |
| <img src="docs/assets/signals/nox.svg" width="32" height="32" alt=""> **NOₓ Index**<br>Oxidizing gas changes | <img src="docs/assets/signals/particles.svg" width="32" height="32" alt=""> **PM4.0**<br>Particles ≤ 4 µm | <img src="docs/assets/signals/pressure.svg" width="32" height="32" alt=""> **Pressure**<br>Barometric pressure |
| <img src="docs/assets/signals/iaq.svg" width="32" height="32" alt=""> **IAQ**<br>Calculated air quality index | <img src="docs/assets/signals/particles.svg" width="32" height="32" alt=""> **PM10**<br>Particles ≤ 10 µm | <img src="docs/assets/signals/light.svg" width="32" height="32" alt=""> **Ambient light**<br>Room brightness |

IAQ is calculated; HA exposes it as **Computed EPA particulate AQI**. VOC and NOx
are indices, not gas concentrations. [Units and measurement details →](docs/user-guide.md#measurements)

## Your air, in Home Assistant

![Live Terrestream readings in Home Assistant](docs/assets/ha-live-dashboard.jpg)

Example dashboard built with standard Home Assistant cards and live readings from
a retail sensor. Arrange cards to suit your home; this dashboard is not installed
automatically.

## From readings to actionable intelligence

Terrestream's apps and web dashboard combine indoor signals with outdoor conditions
to recognize **over 100 unique situations**—including cooking, cleaning and weather
changes—and help you decide when to ventilate, filter or keep windows closed.
[Explore Terrestream Intelligence →](https://terrestream.com/intelligence)

| In Home Assistant | In Terrestream's apps and website |
|---|---|
| Local readings, saved settings and your own automations | Situation recognition, outdoor context and actionable guidance |
| Runs over your local network | Connected intelligence runs through Terrestream's service |
| No Terrestream account or broker required | A Terrestream account enables connected features; Pro adds further intelligence |

Cloud intelligence and Pro features remain in Terrestream's service. Pairing with
HA preserves your existing settings and cloud-sharing choice.

## Before you start

- Home Assistant **2026.9.3 or newer**.
- Sensor firmware **4.1.0 with native Home Assistant support**. Firmware 4.0.72
  does not support this integration.
- Local network access between Home Assistant and the sensor.
- Internet access for installation and firmware updates. Normal readings and
  controls work locally.

Already using MQTT or the older cloud integration? Follow the
[migration guide](docs/migration.md) first to preserve compatible history.

## Install

Install the custom integration, then pair your sensor.

| Method | Steps |
|---|---|
| **Marketplace (Home Assistant 2026.11+)** | [Open Terrestream Local in Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=terrestream&repository=terrestream&category=integration). Connect GitHub if prompted, add the custom repository, and select **Install**. |
| **HACS (before 2026.11)** | Add `https://github.com/terrestream/terrestream` as a custom **Integration** repository. Download **Terrestream Local**, then restart Home Assistant. |
| **Manual** | Download the integration ZIP from [Releases](https://github.com/terrestream/terrestream/releases). Copy its `custom_components/terrestream_local` folder into your HA configuration directory, then restart HA. |

Choose an integration release named `v<version>`; `client-v<version>` tags are
for the Python package. [Detailed installation and upgrades →](docs/user-guide.md#installation-and-upgrades)

## Pair with Home Assistant

1. Connect the sensor to Wi-Fi with the Terrestream app or the monitor's browser setup.
2. In **Settings → Devices & services**, add the discovered R500. If it is missing,
   select **Add integration → Terrestream Local → Approve on the monitor** and enter its IP address.
3. On firmware 5.0.6 or later with local approval support, compare the words on both screens
   and tap **Approve** on the monitor. The request lasts five minutes from the time it appears.
4. Choose a name and area, then add readings to your dashboard.

For older firmware, open **Home Assistant** in the monitor's setup menu and start code pairing.
In Home Assistant, choose **Use an eight-digit pairing code** and enter the code, including leading zeros.

For a new installation, leave **Existing history** set to **New setup**.
[Network settings and pairing help →](docs/user-guide.md#network-and-pairing)

## Everyday use

- **Readings:** 12 measurement entities are enabled by default. Warm-up, cleaning
  and stale readings appear as unavailable, never zero.
- **Settings:** use the sensor's configuration controls in HA. Changes are saved
  on the sensor; no integration reload is needed.
- **Cloud sharing:** **Local only** stops cloud measurement uploads, including
  new readings in the website and mobile app. Update-related traffic may continue.
- **Firmware:** updates come from Terrestream's server. HA connectivity may pause
  briefly during update checks, updates or device setup.

## Help and reference

| Need | Open |
|---|---|
| Pairing, unavailable readings or connection errors | [Troubleshooting](docs/user-guide.md#troubleshooting) |
| Controls, profiles, automations or safe removal | [User guide](docs/user-guide.md) |
| Preserve existing measurement history | [Migration](docs/migration.md) |
| Report a problem | [Issues](https://github.com/terrestream/terrestream/issues) · [Private security reports](SECURITY.md) |
| Develop or contribute | [Contributing](CONTRIBUTING.md) · [Python client](docs/client.md) · [Protocol](docs/protocol.md) |

For support, include HA and firmware versions, reproduction steps, and redacted
integration diagnostics. Keep pairing credentials and HA backups private.

---

Copyright © 2026 Aerodyne Inc. · [terrestream.com](https://terrestream.com)

[Apache License 2.0](LICENSE) · [Notices](NOTICE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

Terrestream is a service mark of Aerodyne Inc. Home Assistant is a trademark of
the Open Home Foundation. Compatibility does not imply certification or endorsement.
See [licensing and marks](docs/licensing.md).
