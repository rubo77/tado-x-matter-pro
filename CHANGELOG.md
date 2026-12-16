# Changelog

## Unreleased

- Schedule blocks can carry a `preset` in their additional data instead of a temperature:
  `eco`, `comfort` and `boost` follow the room's eco and comfort temperatures and the house
  boost temperature like the plan does (a later change of those numbers moves the block with
  them), and `off` - or a temperature of 0, which cannot be a setpoint anyway - turns the room
  off for the block, with frost protection still on guard. A dial turned during an off block
  heats until the next plan change, exactly like during any other block, and extending a block
  or switching the room thermostat to heat while the plan is off does something sane instead
  of falling over.

- Rooms are provisioned by the integration itself: a tado X thermostat commissioned into Home
  Assistant over Matter gets its room automatically, named after its area. Thermostats once seen
  are remembered, so deleting a room does not resurrect it; the house settings can switch the
  provisioning off.
- The room's schedule is optional now. A room without one follows the helper named
  `schedule.<room name>` whenever it exists – created from a dashboard or the helpers page when
  it is needed – and until then follows no plan, exactly like an empty schedule. A missing
  unpinned schedule raises no repair issue.
- The room thermostat exposes the schedule it follows as the `schedule` attribute, and the
  room's title as the `room` attribute, so dashboards can title generated views after the room.
- The room thermostat reports the engine's mode (`schedule`, `eco`, `manual`,
  `timed`, `boost`, `window`, `waiting`, `off`, `frost`) in its `mode`
  attribute, so dashboards can say where the target comes from.
- A room in an off block - a block with no temperature - was "auto" on the room
  thermostat although the engine had switched it off. It now reports "off".
- The room thermostat lists thermostats that lost contact in its
  `unavailable_thermostats` attribute, so a dashboard can flag the room instead
  of showing the last known temperature as if it were live.
- The frost temperature's lower limit in the house settings follows the devices:
  the lowest minimum temperature a commissioned Matter thermostat reports decides,
  so a firmware update lowering it widens the setting without a code change.
- The room thermostat advertises the frost temperature as its minimum, not the
  hardware's 5 degrees: the engine raises every lower wish to the frost temperature,
  so a lower offer in the UI would have been silently corrected.
- The room thermostat exposes the mean of the thermostats' humidity sensors as
  `current_humidity` - the climate attribute dashboards already know - refreshing
  live as the sensors report.
- Provisioning edge cases closed: thermostats already assigned to a room are remembered as seen
  from setup on (not from the first scan), also while automatic creation is switched off, so a
  deleted room can never return; and a thermostat that is enabled after being disabled gets its
  room without waiting for a reload.

## 0.1.0-beta.2 – 2026-11-27

- A thermostat switched back on after a window no longer heats at its old setpoint: the setpoint
  is written while it is still off, then the mode. Retries to a thermostat that already heats send
  only the setpoint, and each call gets its own timeout.

## 0.1.0-beta.1 – 2026-11-19

Initial release.
