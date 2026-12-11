"""Opt-in, pre-platform migration using HA's public registry operation."""

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import entity_sources

from terrestream_local.models import Snapshot

from .const import DOMAIN
from .sensor import SENSORS
from .types import TerrestreamConfigEntry

MQTT = {
    key: key
    for key in (
        "co2",
        "pm1",
        "pm25",
        "pm4",
        "pm10",
        "temperature",
        "humidity",
        "pressure",
        "illuminance",
    )
}
MQTT.update(voc="voc_index", nox="nox_index")
CLOUD_DOMAIN = "terrestream"
CLOUD_DEVICE_ID = "legacy_cloud_device_id"
CLOUD = dict(
    zip(
        (
            "co2_ppm",
            "pm1p0",
            "pm2p5",
            "pm4p0",
            "pm10p0",
            "temperature_c",
            "humidity_pct",
            "bmp_pressure_hpa",
            "lux",
            "voc_index",
            "nox_index",
        ),
        (
            "co2",
            "pm1",
            "pm25",
            "pm4",
            "pm10",
            "temperature",
            "humidity",
            "pressure",
            "illuminance",
            "voc_index",
            "nox_index",
        ),
        strict=True,
    )
)


def _cloud_identifier(device: dr.DeviceEntry) -> str | None:
    identifiers = [
        value for domain, value in device.identifiers if domain == CLOUD_DOMAIN
    ]
    return identifiers[0] if len(identifiers) == 1 else None


def _cloud_key(entity: er.RegistryEntry, device: dr.DeviceEntry) -> str | None:
    if (entity.domain, entity.platform, entity.device_id) != (
        "sensor",
        CLOUD_DOMAIN,
        device.id,
    ):
        return None
    if (identifier := _cloud_identifier(device)) is None:
        return None
    prefix = f"{CLOUD_DOMAIN}_{identifier}_"
    if entity.unique_id.startswith(prefix):
        return CLOUD.get(entity.unique_id.removeprefix(prefix))
    return None


def cloud_history_devices(hass: HomeAssistant) -> dict[str, str]:
    """List registered cloud devices with known measurement entities for confirmation."""
    devices = dr.async_get(hass)
    choices: dict[str, str] = {}
    for entity in er.async_get(hass).entities.values():
        if (
            entity.platform != CLOUD_DOMAIN
            or not entity.device_id
            or entity.device_id in choices
            or not isinstance(
                device := devices.async_get(entity.device_id), dr.DeviceEntry
            )
            or _cloud_key(entity, device) is None
        ):
            continue
        label = device.name_by_user or device.name or "Terrestream"
        details = ", ".join(
            filter(None, (device.serial_number, _cloud_identifier(device)))
        )
        choices[device.id] = f"{label} ({details})"
    return choices


def migrate(hass: HomeAssistant, entry: TerrestreamConfigEntry, data: Snapshot) -> None:
    source = entry.data.get("legacy_source", "none")
    if source == "none":
        return
    uuid = entry.data["credentials"]["uuid"]
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    loaded = entity_sources(hass)
    cloud_device: dr.DeviceEntry | None = None
    if source == CLOUD_DOMAIN:
        selection = entry.data.get(CLOUD_DEVICE_ID)
        if (
            not selection
            or not isinstance(selected := devices.async_get(selection), dr.DeviceEntry)
            or _cloud_identifier(selected) is None
        ):
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="migration_cloud"
            )
        cloud_device = selected
    candidates = []
    targets = set()
    mqtt_prefix = f"{uuid}_"
    for old in registry.entities.values():
        if old.domain != "sensor" or old.platform != source:
            continue
        if cloud_device is not None:
            key = _cloud_key(old, cloud_device)
        else:
            if source != "mqtt" or not old.unique_id.startswith(mqtt_prefix):
                continue
            key = MQTT.get(old.unique_id.removeprefix(mqtt_prefix))
        if key is None:
            continue
        if old.entity_id in loaded:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="migration_active"
            )
        unit = SENSORS[key][2]
        if (
            old.unit_of_measurement != unit
            or (old.capabilities or {}).get("state_class") != "measurement"
        ):
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="migration_units"
            )
        unique_id = f"{uuid}_{key}"
        if key in targets or registry.async_get_entity_id("sensor", DOMAIN, unique_id):
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="migration_duplicate"
            )
        if old.config_entry_id is None or (
            cloud_device is not None
            and old.config_entry_id not in cloud_device.config_entries
        ):
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="migration_owner"
            )
        targets.add(key)
        candidates.append((old, unique_id))
    if not candidates:
        # Idempotent on a retry/restart after all compatible entries moved.
        if any(
            e.platform == DOMAIN and e.config_entry_id == entry.entry_id
            for e in registry.entities.values()
        ):
            return
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="migration_missing"
        )
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, uuid)},
        manufacturer="Terrestream",
        model=data["model"],
        sw_version=data["firmware"],
        name="Terrestream R500",
    )
    changed = []
    try:
        for old, unique_id in candidates:
            registry.async_update_entity_platform(
                old.entity_id,
                DOMAIN,
                new_config_entry_id=entry.entry_id,
                **({"new_unique_id": unique_id} if unique_id != old.unique_id else {}),
                new_device_id=device.id,
            )
            changed.append(old)
    except (ValueError, KeyError) as err:
        for old in reversed(changed):
            current = registry.async_get(old.entity_id)
            assert current is not None and old.config_entry_id is not None
            registry.async_update_entity_platform(
                old.entity_id,
                old.platform,
                new_config_entry_id=old.config_entry_id,
                **(
                    {"new_unique_id": old.unique_id}
                    if current.unique_id != old.unique_id
                    else {}
                ),
                new_device_id=old.device_id,
            )
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="migration_restored"
        ) from err
    # IDs, names, entity areas, disabled states and statistic IDs stay intact.
    if device.area_id is None:
        areas = {
            old.area_id
            or (
                previous.area_id
                if old.device_id and (previous := devices.async_get(old.device_id))
                else None
            )
            for old, _ in candidates
        }
        if len(areas) == 1 and None not in areas:
            devices.async_update_device(device.id, area_id=areas.pop())
    completed = dict(entry.data)
    completed.pop(CLOUD_DEVICE_ID, None)
    hass.config_entries.async_update_entry(
        entry,
        data={
            **completed,
            "legacy_source": "none",
            "migrated_entity_ids": [old.entity_id for old, _ in candidates],
        },
    )
