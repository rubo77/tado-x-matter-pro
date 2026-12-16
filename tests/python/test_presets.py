"""Blocks can carry a preset instead of a temperature: off, eco, comfort or boost."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.python.conftest import KITCHEN, house_entry

type Setup = Callable[..., Awaitable[MockConfigEntry]]
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# Eco in the early morning, off over midday, boost in the afternoon, plain comfort in the evening.
PRESET_DAY = {
    day: [
        {"from": "06:00:00", "to": "08:00:00", "data": {"preset": "eco"}},
        {"from": "08:00:00", "to": "12:00:00", "data": {"preset": "off"}},
        {"from": "12:00:00", "to": "14:00:00", "data": {"preset": "boost"}},
        {"from": "20:00:00", "to": "24:00:00"},
    ]
    for day in DAYS
}


def local(hour: int, minute: int = 0, days: int = 0) -> datetime:
    today = dt_util.now().date() + timedelta(days=days)
    return datetime.combine(today, time(hour, minute), dt_util.get_default_time_zone())


# The schedule helper keeps its own timer to its next block edge.
@pytest.mark.parametrize("expected_lingering_timers", [True])
@pytest.mark.parametrize(
    ("hour", "temperature", "mode"),
    [
        (7, 18.0, "schedule"),  # the eco preset targets the eco temperature
        (10, None, "off"),  # off: the climate stays auto, the plan decides, the target empty
        (13, 30.0, "schedule"),  # boost: the house boost temperature
        (21, 21.0, "schedule"),  # no data: the comfort temperature
    ],
)
async def test_a_block_preset_drives_the_room(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    hour: int,
    temperature: float | None,
    mode: str,
) -> None:
    freezer.move_to(dt_util.as_utc(local(hour)))
    assert await async_setup_component(
        hass, "schedule", {"schedule": {"presets": {"name": "Presets", **PRESET_DAY}}}
    )
    entry = house_entry({"Kitchen": {**KITCHEN, "schedule": "schedule.presets"}})
    entry.add_to_hass(hass)
    hass.states.async_set("binary_sensor.kitchen_window", "off")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    climate = hass.states.get("climate.kitchen_heating")
    assert climate is not None
    assert climate.state == "auto"  # the plan decides, whatever the plan asks for
    assert climate.attributes.get("temperature") == temperature
    sensor = hass.states.get("sensor.kitchen_heating_mode")
    assert sensor is not None
    assert sensor.state == mode
