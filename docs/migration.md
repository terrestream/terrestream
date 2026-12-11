# Preserve existing measurement history

For the **Terrestream℠ Indoor Air Quality sensor**.

Migration is optional. Back up Home Assistant first. Do not delete existing
entities or recorder statistics. Only same-device, same-meaning measurements with
compatible units/statistics move. Entity IDs, names, entity areas, disabled states,
and recorder statistic IDs stay intact. Website Pro insights are not migrated.

## From MQTT discovery

1. Record the existing sensor measurement entities you want to keep. Disable those
   entities in their HA settings and reload MQTT so they are no longer loaded.
   Keep the entities in HA's registry; do not disable unrelated MQTT devices.
2. Disable the device's user-managed MQTT connection before enabling its native
   HA pairing. Its stored broker preferences can remain saved for rollback.
3. Add Terrestream Local, pair on the physical sensor, and select **Preserve MQTT
   measurement history** during setup.
4. Verify the original entity IDs now belong to Terrestream Local. Re-enable any
   migrated entities you disabled in step 1. Confirm dashboards and automations
   still reference the intended entities.
5. Remove obsolete retained discovery configuration messages for this sensor only,
   using your broker's administration tools after recording the exact old topics.
   Do not purge a broker-wide discovery prefix or remove another device's messages.
   Leaving retained messages can cause the old MQTT integration to recreate entries.

Matching uses the hardware UUID plus known legacy metric suffixes, never a room
name. CO₂, particulate measurements, temperature, humidity, pressure, illuminance,
VOC index and NOx index can migrate. Ambiguous computed/estimated index histories
are deliberately not relabeled as a different measurement.

## From the older Terrestream cloud component

1. Find the old Terrestream cloud device in **Settings → Devices & services**.
   Identify the device that belongs to the sensor you will pair. Check its serial
   number when available, particularly if several devices have the same name.
2. In the old integration, enable **disable raw signals** and reload it, or disable
   the old measurement entities and reload. Keep the devices and entities in the
   registries. Cloud insights can remain enabled.
3. Add Terrestream Local, choose **Preserve cloud measurement history**, and select
   the matching **Previous Terrestream cloud device**. The selector only lists
   devices with registered legacy measurement entities. If you cannot identify the
   correct device, choose **New setup** and leave the old history untouched.
4. Verify the original measurement entity IDs and history, then re-enable migrated
   entities as needed. Leave cloud insight entities with the older integration.

The old integration registered a cloud device ID rather than the hardware UUID.
Terrestream Local uses your selection and the HA device and entity registries to
find the old measurements. It does not need cloud credentials, a live connection
to the cloud service, or access to the old integration's runtime data.

## If migration pauses

HA shows a setup error and a repair notice. Common causes are still-loaded old
entities, a missing cloud device selection, different units/state classes, or an
existing local entity that would create two histories for the same measurement.
If cloud migration was already pending before the update, use **Reconfigure** on
the Terrestream Local entry to confirm the old cloud device. For other conflicts,
resolve the stated issue and reload the local integration. Choose which history to
keep manually where there are duplicates; the integration will not merge or erase it.

All candidates are checked before registry changes begin. If a registry operation
fails, earlier moves are rolled back to their previous integration. Successful
migration records completion, so reloading does not repeat the move. A single
shared old device area is carried over if the new device has no area; an existing
new-device area is preserved. Migration is covered by registry tests; testing
with existing physical MQTT/cloud installations remains pending.
