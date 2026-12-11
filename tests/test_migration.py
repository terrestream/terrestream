"""Registry migration preserves statistics identity and unrelated entities."""

import pytest
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.terrestream_local.migration import cloud_history_devices, migrate

from .test_client import UUID, snapshot
from .test_integration import config_entry


@pytest.mark.parametrize(
    "source,old_key",
    [("mqtt", f"{UUID}_co2"), ("terrestream", "terrestream_42_co2_ppm")],
)
async def test_migration_keeps_history_entity_id_and_other_device(
    hass, source, old_key
):
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    old_config = MockConfigEntry(domain=source)
    old_config.add_to_hass(hass)
    old_device = devices.async_get_or_create(
        config_entry_id=old_config.entry_id,
        identifiers={(source, "42" if source == "terrestream" else UUID)},
        name="Bedroom",
    )
    old = registry.async_get_or_create(
        "sensor",
        source,
        old_key,
        config_entry=old_config,
        device_id=old_device.id,
        suggested_object_id="bedroom_co2",
        unit_of_measurement="ppm",
        capabilities={"state_class": "measurement"},
    )
    registry.async_update_entity(
        old.entity_id, name="My bedroom", disabled_by=er.RegistryEntryDisabler.USER
    )
    other_device = devices.async_get_or_create(
        config_entry_id=old_config.entry_id,
        identifiers={(source, "43")},
        name="Bedroom",
    )
    unrelated = registry.async_get_or_create(
        "sensor",
        source,
        "terrestream_43_co2_ppm",
        config_entry=old_config,
        device_id=other_device.id,
        unit_of_measurement="ppm",
        capabilities={"state_class": "measurement"},
    )
    insight = registry.async_get_or_create(
        "sensor",
        source,
        "terrestream_42_insight_ventilation_coach",
        config_entry=old_config,
        device_id=old_device.id,
    )
    mismatched = registry.async_get_or_create(
        "sensor",
        source,
        "terrestream_43_temperature_c",
        config_entry=old_config,
        device_id=old_device.id,
    )
    local = config_entry()
    local.add_to_hass(hass)
    options = (
        {"legacy_cloud_device_id": old_device.id} if source == "terrestream" else {}
    )
    hass.config_entries.async_update_entry(
        local, data={**local.data, "legacy_source": source, **options}
    )
    if source == "terrestream":
        assert cloud_history_devices(hass) == {
            old_device.id: "Bedroom (42)",
            other_device.id: "Bedroom (43)",
        }
        assert source not in hass.data
    migrate(hass, local, snapshot())
    moved = registry.async_get(old.entity_id)
    assert moved.platform == "terrestream_local"
    assert moved.config_entry_id == local.entry_id
    assert moved.name == "My bedroom"
    assert moved.disabled_by == er.RegistryEntryDisabler.USER
    assert moved.unique_id == f"{UUID}_co2"
    assert moved.entity_id == "sensor.bedroom_co2"
    assert registry.async_get(unrelated.entity_id).platform == source
    assert registry.async_get(insight.entity_id).platform == source
    assert registry.async_get(mismatched.entity_id).platform == source
    assert moved.device_id != old_device.id
    assert "legacy_cloud_device_id" not in local.data
    migrate(hass, local, snapshot())  # Saved completion makes a reload a no-op.


async def test_migration_checks_all_candidates_before_moving_any(hass):
    registry = er.async_get(hass)
    old = MockConfigEntry(domain="mqtt")
    old.add_to_hass(hass)
    valid = registry.async_get_or_create(
        "sensor",
        "mqtt",
        f"{UUID}_co2",
        config_entry=old,
        unit_of_measurement="ppm",
        capabilities={"state_class": "measurement"},
    )
    registry.async_get_or_create(
        "sensor",
        "mqtt",
        f"{UUID}_temperature",
        config_entry=old,
        unit_of_measurement="unknown",
        capabilities={"state_class": "measurement"},
    )
    local = config_entry()
    local.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        local, data={**local.data, "legacy_source": "mqtt"}
    )
    with pytest.raises(ConfigEntryNotReady):
        migrate(hass, local, snapshot())
    assert registry.async_get(valid.entity_id).platform == "mqtt"


@pytest.mark.parametrize("selection", [None, "missing_device"])
async def test_cloud_identity_requires_a_valid_user_selection(hass, selection):
    local = config_entry()
    local.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        local,
        data={
            **local.data,
            "legacy_source": "terrestream",
            "legacy_cloud_device_id": selection,
        },
    )
    with pytest.raises(ConfigEntryNotReady) as error:
        migrate(hass, local, snapshot())
    assert error.value.translation_key == "migration_cloud"


@pytest.mark.parametrize("ambiguous", [True, False])
async def test_cloud_migration_rejects_untrusted_registry_bindings(hass, ambiguous):
    registry = er.async_get(hass)
    owner = MockConfigEntry(domain="terrestream")
    owner.add_to_hass(hass)
    other = MockConfigEntry(domain="terrestream")
    other.add_to_hass(hass)
    identifiers = {("terrestream", "42")}
    if ambiguous:
        identifiers.add(("terrestream", "43"))
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=owner.entry_id, identifiers=identifiers
    )
    old = registry.async_get_or_create(
        "sensor",
        "terrestream",
        "terrestream_42_co2_ppm",
        config_entry=other,
        device_id=device.id,
        unit_of_measurement="ppm",
        capabilities={"state_class": "measurement"},
    )
    local = config_entry()
    local.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        local,
        data={
            **local.data,
            "legacy_source": "terrestream",
            "legacy_cloud_device_id": device.id,
        },
    )
    if ambiguous:
        assert cloud_history_devices(hass) == {}
    with pytest.raises(ConfigEntryNotReady) as error:
        migrate(hass, local, snapshot())
    assert error.value.translation_key == (
        "migration_cloud" if ambiguous else "migration_owner"
    )
    assert registry.async_get(old.entity_id) == old


@pytest.mark.parametrize("source", ["mqtt", "terrestream"])
async def test_migration_restores_prior_ownership_after_registry_failure(hass, source):
    from unittest.mock import patch

    registry = er.async_get(hass)
    old = MockConfigEntry(domain=source)
    old.add_to_hass(hass)
    cloud = source == "terrestream"
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=old.entry_id,
        identifiers={(source, "42" if cloud else UUID)},
    )
    originals = []
    for key, cloud_key, unit in [
        ("co2", "co2_ppm", "ppm"),
        ("temperature", "temperature_c", "°C"),
    ]:
        originals.append(
            registry.async_get_or_create(
                "sensor",
                source,
                f"terrestream_42_{cloud_key}" if cloud else f"{UUID}_{key}",
                config_entry=old,
                device_id=device.id,
                unit_of_measurement=unit,
                capabilities={"state_class": "measurement"},
            )
        )
    local = config_entry()
    local.add_to_hass(hass)
    selection = {"legacy_cloud_device_id": device.id} if cloud else {}
    hass.config_entries.async_update_entry(
        local, data={**local.data, "legacy_source": source, **selection}
    )
    original = registry.async_update_entity_platform
    count = 0

    def fail_second(*args, **kwargs):
        nonlocal count
        count += 1
        if count == 2:
            raise ValueError("injected registry failure")
        return original(*args, **kwargs)

    with (
        patch.object(registry, "async_update_entity_platform", side_effect=fail_second),
        pytest.raises(ConfigEntryNotReady) as error,
    ):
        migrate(hass, local, snapshot())
    assert error.value.translation_key == "migration_restored"
    for previous in originals:
        restored = registry.async_get(previous.entity_id)
        assert restored.platform == source
        assert restored.config_entry_id == old.entry_id
        assert restored.device_id == device.id
        assert restored.unique_id == previous.unique_id
    assert local.data["legacy_source"] == source


async def test_migration_rejects_existing_destination_history(hass):
    registry = er.async_get(hass)
    old = MockConfigEntry(domain="mqtt")
    old.add_to_hass(hass)
    registry.async_get_or_create(
        "sensor",
        "mqtt",
        f"{UUID}_co2",
        config_entry=old,
        unit_of_measurement="ppm",
        capabilities={"state_class": "measurement"},
    )
    local = config_entry()
    local.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        local, data={**local.data, "legacy_source": "mqtt"}
    )
    registry.async_get_or_create(
        "sensor", "terrestream_local", f"{UUID}_co2", config_entry=local
    )
    with pytest.raises(ConfigEntryNotReady):
        migrate(hass, local, snapshot())
