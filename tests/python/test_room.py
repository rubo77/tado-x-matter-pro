"""Rooms in Home Assistant: plan, windows, manual changes, the room thermostat and numbers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, cast

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.tado_x_matter_pro.const import DOMAIN
from tests.python.conftest import BATHROOM, HOUSE_OPTIONS, KITCHEN, FakeTrv, house_entry, set_inputs

type Setup = Callable[..., Awaitable[MockConfigEntry]]

# The kitchen is in an area (device "Heating"), the bathroom is not (device named after the room).
ROOM_IDS = {"kitchen": "kitchen_heating", "bathroom": "bathroom"}


def trv_state(hass: HomeAssistant, entity_id: str) -> tuple[str, float | None]:
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state, state.attributes.get("temperature")


def mode(hass: HomeAssistant, room: str) -> str:
    state = hass.states.get(f"sensor.{ROOM_IDS[room]}_mode")
    assert state is not None
    return state.state


async def advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def test_rooms_follow_their_schedule(hass: HomeAssistant, setup_house: Setup) -> None:
    await setup_house()
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 21.0)
    assert trv_state(hass, "climate.bath_trv") == ("heat", 18.0)
    assert mode(hass, "kitchen") == "schedule"
    assert mode(hass, "bathroom") == "eco"
    room = hass.states.get("climate.kitchen_heating")
    assert room is not None
    assert room.state == "auto"
    assert room.attributes["temperature"] == 21.0

    set_inputs(hass, bathroom="on")
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.bath_trv") == ("heat", 21.0)
    assert trv_state(hass, "climate.bath_tub_trv") == ("heat", 21.0)


async def test_block_temperature_and_away(hass: HomeAssistant, setup_house: Setup) -> None:
    await setup_house()
    hass.states.async_set("schedule.ground_floor", "on", {"temperature": 22.5})
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 22.5)

    set_inputs(hass, away="on")
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 18.0)
    assert mode(hass, "kitchen") == "eco"


async def test_window_switches_off_after_the_delay_and_back_on(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    set_inputs(hass, kitchen_window="on")
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.kitchen_trv")[0] == "heat"

    await advance(hass, freezer, 30)
    assert trv_state(hass, "climate.kitchen_trv")[0] == "off"
    assert mode(hass, "kitchen") == "window"
    window = hass.states.get("binary_sensor.kitchen_heating_window_open")
    assert window is not None
    assert window.state == "on"

    back_on = hass.states.get("sensor.kitchen_heating_back_on")
    assert back_on is not None
    assert back_on.state == "unknown"  # no countdown while the window is still open

    set_inputs(hass, kitchen_window="off")
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "waiting"
    back_on = hass.states.get("sensor.kitchen_heating_back_on")
    assert back_on is not None
    resumes = dt_util.parse_datetime(back_on.state)
    assert resumes is not None
    assert abs(resumes - (dt_util.utcnow() + timedelta(minutes=5))) < timedelta(seconds=1)
    await advance(hass, freezer, 5 * 60)
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 21.0)
    assert mode(hass, "kitchen") == "schedule"
    back_on = hass.states.get("sensor.kitchen_heating_back_on")
    assert back_on is not None
    assert back_on.state == "unknown"


async def test_a_door_opened_for_seconds_changes_nothing(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    trvs: dict[str, FakeTrv],
) -> None:
    await setup_house()
    writes = len(trvs["climate.kitchen_trv"].writes)
    set_inputs(hass, kitchen_window="on")
    await hass.async_block_till_done()
    await advance(hass, freezer, 5)
    set_inputs(hass, kitchen_window="off")
    await hass.async_block_till_done()
    await advance(hass, freezer, 60)
    assert len(trvs["climate.kitchen_trv"].writes) == writes
    assert mode(hass, "kitchen") == "schedule"


async def test_dial_turn_holds_syncs_siblings_until_the_next_change(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    trvs: dict[str, FakeTrv],
) -> None:
    await setup_house()
    set_inputs(hass, bathroom="on")
    await hass.async_block_till_done()

    trvs["climate.bath_trv"].dial(23.0)
    await hass.async_block_till_done()
    await advance(hass, freezer, 4)
    assert mode(hass, "bathroom") == "manual"
    assert trv_state(hass, "climate.bath_tub_trv") == ("heat", 23.0)
    assert trv_state(hass, "climate.bath_trv") == ("heat", 23.0)

    set_inputs(hass, bathroom="off")
    await hass.async_block_till_done()
    assert mode(hass, "bathroom") == "eco"
    assert trv_state(hass, "climate.bath_trv") == ("heat", 18.0)


async def test_a_reading_while_the_dial_settles_does_not_turn_it_back(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    trvs: dict[str, FakeTrv],
) -> None:
    await setup_house()
    set_inputs(hass, bathroom="on")
    await hass.async_block_till_done()
    await advance(hass, freezer, 120)  # our writes have settled
    turned = trvs["climate.bath_trv"]
    writes = len(turned.writes)

    turned.dial(23.0)
    await hass.async_block_till_done()
    await advance(hass, freezer, 1)
    trvs["climate.bath_tub_trv"].read(20.3)  # the sibling reports while the dial settles
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.bath_trv") == ("heat", 23.0)

    await advance(hass, freezer, 4)
    assert mode(hass, "bathroom") == "manual"
    assert turned.writes[writes:] == []
    assert trv_state(hass, "climate.bath_tub_trv") == ("heat", 23.0)


async def test_unavailable_inputs_keep_their_last_state(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    trvs: dict[str, FakeTrv],
) -> None:
    await setup_house()
    trvs["climate.kitchen_trv"].dial(23.0)
    await hass.async_block_till_done()
    await advance(hass, freezer, 4)
    assert mode(hass, "kitchen") == "manual"

    set_inputs(hass, ground_floor="unavailable")
    await hass.async_block_till_done()
    set_inputs(hass, ground_floor="on")
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "manual"  # a schedule blip is not a plan change
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 23.0)

    set_inputs(hass, away="on")
    await hass.async_block_till_done()
    set_inputs(hass, away="unavailable")
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "eco"
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 18.0)


async def test_inputs_unavailable_after_a_restart_keep_the_last_decision(
    hass: HomeAssistant,
    setup_house: Setup,
    trvs: dict[str, FakeTrv],
) -> None:
    entry = await setup_house()
    set_inputs(hass, away="on")
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    set_inputs(hass, away="unavailable")  # the kitchen block is still on
    writes = len(trvs["climate.kitchen_trv"].writes)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "eco"
    assert trvs["climate.kitchen_trv"].writes[writes:] == []


async def test_readings_alone_do_not_write_the_store(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    trvs: dict[str, FakeTrv],
    hass_storage: dict[str, Any],
) -> None:
    await setup_house()
    await advance(hass, freezer, 5)
    hass_storage.pop(DOMAIN, None)

    for reading in (20.1, 20.2, 20.3):
        trvs["climate.bath_trv"].read(reading)
        hass.states.async_set("schedule.ground_floor", "on", {"next_event": None})
        await advance(hass, freezer, 5)
    assert DOMAIN not in hass_storage

    set_inputs(hass, ground_floor="off")
    await hass.async_block_till_done()
    await advance(hass, freezer, 5)
    assert DOMAIN in hass_storage


async def test_our_own_writes_are_not_manual_changes(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    set_inputs(hass, bathroom="on")
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    assert mode(hass, "bathroom") == "schedule"
    assert mode(hass, "kitchen") == "schedule"


async def test_room_thermostat_modes(hass: HomeAssistant, setup_house: Setup) -> None:
    await setup_house()
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": "climate.kitchen_heating", "temperature": 23.5},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 23.5)
    room = hass.states.get("climate.kitchen_heating")
    assert room is not None
    assert room.state == "heat"

    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": "climate.kitchen_heating", "hvac_mode": "off"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.kitchen_trv")[0] == "off"
    assert mode(hass, "kitchen") == "off"
    set_inputs(hass, ground_floor="off")  # room off survives plan changes
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "off"

    await hass.services.async_call(
        "climate", "turn_on", {"entity_id": "climate.kitchen_heating"}, blocking=True
    )
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 18.0)
    assert mode(hass, "kitchen") == "eco"


async def test_numbers_change_the_plan(hass: HomeAssistant, setup_house: Setup) -> None:
    await setup_house()
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.kitchen_heating_comfort_temperature", "value": 22},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 22.0)
    number = hass.states.get("number.kitchen_heating_comfort_temperature")
    assert number is not None
    assert number.state == "22.0"


async def test_reload_writes_nothing(
    hass: HomeAssistant, setup_house: Setup, trvs: dict[str, FakeTrv]
) -> None:
    entry = await setup_house()
    writes = {eid: len(trv.writes) for eid, trv in trvs.items()}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert {eid: len(trv.writes) for eid, trv in trvs.items()} == writes
    assert mode(hass, "kitchen") == "schedule"


async def test_change_while_stopped_becomes_a_hold(
    hass: HomeAssistant, setup_house: Setup, trvs: dict[str, FakeTrv]
) -> None:
    entry = await setup_house()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    trvs["climate.kitchen_trv"].dial(19.5)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "manual"
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 19.5)


async def test_entities_belong_to_the_room_device(hass: HomeAssistant, setup_house: Setup) -> None:
    entry = await setup_house()
    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    by_room: dict[str | None, set[str]] = {}
    for entity in entities:
        by_room.setdefault(entity.config_subentry_id, set()).add(entity.entity_id)
    assert len(by_room) == 3  # two rooms, and the house (no subentry)
    kitchen = next(ids for ids in by_room.values() if "climate.kitchen_heating" in ids)
    assert kitchen == {
        "climate.kitchen_heating",
        "sensor.kitchen_heating_mode",
        "number.kitchen_heating_comfort_temperature",
        "number.kitchen_heating_eco_temperature",
        "binary_sensor.kitchen_heating_window_open",
        "binary_sensor.kitchen_heating_window_open_too_long",
        "sensor.kitchen_heating_back_on",
        "button.kitchen_heating_resume_schedule",
        "sensor.kitchen_heating_next_change",
    }
    assert by_room[None] == {
        "button.heating_resume_all_rooms",
        "sensor.heating_rooms_off_schedule",
    }
    climate = registry.async_get("climate.kitchen_heating")
    assert climate is not None
    assert {registry.async_get(e).device_id for e in kitchen} == {climate.device_id}  # type: ignore[union-attr]


async def test_an_away_sensor_that_never_reports_does_not_keep_rooms_idle(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    # e.g. a deleted helper: it never reports, and after the start grace counts as off
    options = {**HOUSE_OPTIONS, "idle_sensors": ["input_boolean.away", "input_boolean.gone"]}
    await setup_house(house_entry(options=options))
    set_inputs(hass, away="on")
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "eco"
    await advance(hass, freezer, 5 * 60)

    set_inputs(hass, away="off")
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "schedule"


async def test_a_window_contact_not_back_after_a_restart_keeps_the_room_off(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_house()
    set_inputs(hass, kitchen_window="on")
    await hass.async_block_till_done()
    await advance(hass, freezer, 30)
    assert mode(hass, "kitchen") == "window"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    set_inputs(hass, kitchen_window="unavailable")

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "window"
    await advance(hass, freezer, 4 * 60)
    assert mode(hass, "kitchen") == "window"
    assert trv_state(hass, "climate.kitchen_trv")[0] == "off"

    set_inputs(hass, kitchen_window="off")  # it reports again
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "waiting"


async def test_a_late_report_of_our_own_write_is_not_a_change_while_down(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    trvs: dict[str, FakeTrv],
) -> None:
    entry = await setup_house()  # the kitchen thermostat is known at 21
    trv = trvs["climate.kitchen_trv"]
    accepted: list[dict[str, Any]] = []

    async def report_later(**kwargs: Any) -> None:
        accepted.append(kwargs)  # the thermostat reports only after the call's context expired

    trv.async_set_temperature = report_later  # type: ignore[method-assign]
    set_inputs(hass, ground_floor="off")  # the plan writes 18
    await hass.async_block_till_done()
    assert accepted
    await advance(hass, freezer, 8)
    trv.dial(float(accepted[-1]["temperature"]))  # our value, without our context
    await hass.async_block_till_done()
    await advance(hass, freezer, 60)
    assert mode(hass, "kitchen") == "eco"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "eco"


async def test_a_dial_turned_while_stopped_is_a_hold_also_if_never_written(
    hass: HomeAssistant, setup_house: Setup, trvs: dict[str, FakeTrv]
) -> None:
    entry = await setup_house()
    assert trvs["climate.bath_trv"].writes == []  # already at the idle temperature
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    trvs["climate.bath_trv"].dial(23.0)
    await hass.async_block_till_done()

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert mode(hass, "bathroom") == "manual"
    assert trv_state(hass, "climate.bath_trv") == ("heat", 23.0)
    assert trv_state(hass, "climate.bath_tub_trv") == ("heat", 23.0)


async def test_while_a_window_pauses_the_room_its_target_is_what_it_returns_to(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": "climate.kitchen_heating", "temperature": 24},
        blocking=True,
    )
    set_inputs(hass, kitchen_window="on")
    await hass.async_block_till_done()
    await advance(hass, freezer, 30)
    assert mode(hass, "kitchen") == "window"
    room = hass.states.get("climate.kitchen_heating")
    assert room is not None
    assert room.attributes["temperature"] == 24  # the hold, not the plan's 21

    await hass.services.async_call(
        "climate", "turn_off", {"entity_id": "climate.kitchen_heating"}, blocking=True
    )
    await hass.async_block_till_done()
    room = hass.states.get("climate.kitchen_heating")
    assert room is not None
    assert room.attributes["temperature"] is None  # switched off: nothing to return to


async def test_changing_either_number_ends_a_hold(hass: HomeAssistant, setup_house: Setup) -> None:
    await setup_house()
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": "climate.kitchen_heating", "temperature": 23.5},
        blocking=True,
    )
    assert mode(hass, "kitchen") == "manual"
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.kitchen_heating_eco_temperature", "value": 17},  # not used now
        blocking=True,
    )
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "schedule"
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 21.0)


async def test_turning_the_dial_back_after_a_schedule_edge_is_a_hold(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    trvs: dict[str, FakeTrv],
) -> None:
    await setup_house()  # comfort 21, confirmed
    set_inputs(hass, ground_floor="off")  # the block ends: 18, confirmed
    await hass.async_block_till_done()
    await advance(hass, freezer, 5 * 60)
    trvs["climate.kitchen_trv"].dial(21.0)  # someone wants the comfort back
    await advance(hass, freezer, 4)
    assert mode(hass, "kitchen") == "manual"
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 21.0)


async def test_a_write_still_on_its_way_when_stopping_is_no_change_while_down(
    hass: HomeAssistant, setup_house: Setup, trvs: dict[str, FakeTrv]
) -> None:
    entry = await setup_house()
    kitchen = trvs["climate.kitchen_trv"]
    kitchen.queue_writes = True
    set_inputs(hass, ground_floor="off")  # 18 is sent, not reported yet
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    kitchen.queue_writes = False
    kitchen.deliver()  # it arrives while Home Assistant is down
    await hass.async_block_till_done()

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "eco"


# --- WP7 scenarios: the owner's rules end to end ---


async def open_window(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    set_inputs(hass, kitchen_window="on")
    await hass.async_block_till_done()
    await advance(hass, freezer, 30)  # the open delay


async def hold(hass: HomeAssistant, temperature: float) -> None:
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": "climate.kitchen_heating", "temperature": temperature},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_a_dial_turned_while_the_window_is_open_heats_until_the_next_opening(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    trvs: dict[str, FakeTrv],
) -> None:
    await setup_house()
    await open_window(hass, freezer)
    assert trv_state(hass, "climate.kitchen_trv")[0] == "off"
    trvs["climate.kitchen_trv"].dial(23.0, hvac_mode="heat")  # heat back on by hand
    await advance(hass, freezer, 4)
    assert mode(hass, "kitchen") == "manual"
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 23.0)

    set_inputs(hass, kitchen_window="off")  # closed: it keeps heating, no wait needed
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 23.0)
    await advance(hass, freezer, 5 * 60)
    await open_window(hass, freezer)  # a new opening switches off again
    assert trv_state(hass, "climate.kitchen_trv")[0] == "off"


async def test_a_hold_from_before_the_window_returns_after_the_wait(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    await hold(hass, 24)
    await open_window(hass, freezer)
    assert trv_state(hass, "climate.kitchen_trv")[0] == "off"
    set_inputs(hass, kitchen_window="off")
    await hass.async_block_till_done()
    await advance(hass, freezer, 5 * 60)
    assert mode(hass, "kitchen") == "manual"
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 24.0)


async def test_a_schedule_edge_during_an_opening_brings_the_plan_after_it(
    hass: HomeAssistant, setup_house: Setup, freezer: FrozenDateTimeFactory
) -> None:
    await setup_house()
    await hold(hass, 24)
    await open_window(hass, freezer)
    set_inputs(hass, ground_floor="off")  # the block ends while the window is open
    await hass.async_block_till_done()
    set_inputs(hass, kitchen_window="off")
    await hass.async_block_till_done()
    await advance(hass, freezer, 5 * 60)
    assert mode(hass, "kitchen") == "eco"  # the plan, not the old 24
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 18.0)


async def test_away_ends_holds_and_its_end_brings_the_plan(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    await setup_house()
    await hold(hass, 23)
    set_inputs(hass, away="on")
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "eco"
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 18.0)
    set_inputs(hass, away="off")
    await hass.async_block_till_done()
    assert mode(hass, "kitchen") == "schedule"
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 21.0)


@pytest.mark.parametrize(
    ("phase", "steps", "expected"),
    [
        ("opening", [("on", 10)], ("window", "off")),  # the rest of the open delay runs on
        ("open", [("on", 30)], ("window", "off")),
        ("waiting", [("on", 30), ("off", 60)], ("waiting", "off")),
    ],
)
async def test_a_restart_in_each_window_phase_with_a_hold_writes_nothing_needless(
    hass: HomeAssistant,
    setup_house: Setup,
    freezer: FrozenDateTimeFactory,
    trvs: dict[str, FakeTrv],
    phase: str,
    steps: list[tuple[str, int]],
    expected: tuple[str, str],
) -> None:
    entry = await setup_house()
    await hold(hass, 23)
    for window, seconds in steps:
        set_inputs(hass, kitchen_window=window)
        await advance(hass, freezer, seconds)
    writes = len(trvs["climate.kitchen_trv"].writes)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(trvs["climate.kitchen_trv"].writes) == writes, phase
    await advance(hass, freezer, 25)  # the open delay ends for "opening"
    assert (mode(hass, "kitchen"), trv_state(hass, "climate.kitchen_trv")[0]) == expected, phase

    set_inputs(hass, kitchen_window="off")
    await hass.async_block_till_done()
    await advance(hass, freezer, 5 * 60)
    assert mode(hass, "kitchen") == "manual", phase  # the hold survived
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 23.0), phase


async def test_two_rooms_on_one_schedule_follow_it_and_keep_their_own_holds(
    hass: HomeAssistant, setup_house: Setup, trvs: dict[str, FakeTrv]
) -> None:
    living = {**BATHROOM, "schedule": "schedule.ground_floor"}
    await setup_house(house_entry({"Kitchen": KITCHEN, "Living": living}))
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 21.0)
    assert trv_state(hass, "climate.bath_trv") == ("heat", 21.0)

    await hold(hass, 23)  # only the kitchen
    assert trv_state(hass, "climate.bath_trv") == ("heat", 21.0)
    living_mode = hass.states.get("sensor.living_mode")
    assert living_mode is not None
    assert living_mode.state == "schedule"

    set_inputs(hass, ground_floor="off")  # one edge for both
    await hass.async_block_till_done()
    assert trv_state(hass, "climate.kitchen_trv") == ("heat", 18.0)
    assert trv_state(hass, "climate.bath_tub_trv") == ("heat", 18.0)
    assert mode(hass, "kitchen") == "eco"


async def test_the_room_thermostat_exposes_the_thermostats_humidity(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    """Humidity is the mean of the humidity sensors on the thermostats' devices, live."""
    entry = await setup_house()
    registry = er.async_get(hass)
    trv_entry = registry.async_get("climate.kitchen_trv")
    assert trv_entry is not None
    device_id = trv_entry.device_id
    humidity = registry.async_get_or_create(
        "sensor",
        "matter",
        "uid-kitchen-humidity",
        device_id=device_id,
        suggested_object_id="kitchen_humidity",
        original_device_class=SensorDeviceClass.HUMIDITY,
    )
    attrs = {"device_class": "humidity"}
    hass.states.async_set(humidity.entity_id, "55.4", attrs)
    # The sensors of a thermostat exist before the integration starts; the reload
    # stands in for that: discovery and subscription happen at the start.
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    def room_attributes() -> dict[str, Any]:
        state = hass.states.get("climate.kitchen_heating")
        assert state is not None
        return state.attributes

    assert room_attributes()["current_humidity"] == 55.4

    hass.states.async_set(humidity.entity_id, "61.2", attrs)
    await hass.async_block_till_done()
    assert room_attributes()["current_humidity"] == 61.2

    hass.states.async_set(humidity.entity_id, "unavailable")
    await hass.async_block_till_done()
    assert "current_humidity" not in room_attributes()


async def test_the_room_thermostat_advertises_the_frost_temperature_as_minimum(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    """Nothing below the frost temperature ever reaches a TRV, so the UI must not offer it."""
    await setup_house(house_entry(options={**HOUSE_OPTIONS, "frost_temperature": 6.5}))
    state = hass.states.get("climate.kitchen_heating")
    assert state is not None
    assert state.attributes["min_temp"] == 6.5


async def test_the_room_thermostat_reports_thermostats_that_lost_contact(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    """A thermostat that drops off the mesh is flagged, so the UI can show the loss."""
    await setup_house()

    def attribute() -> list[str]:
        state = hass.states.get("climate.kitchen_heating")
        assert state is not None
        return cast("list[str]", state.attributes["unavailable_thermostats"])

    assert attribute() == []

    hass.states.async_set("climate.kitchen_trv", "unavailable")
    await hass.async_block_till_done()
    assert attribute() == ["climate.kitchen_trv"]

    hass.states.async_set("climate.kitchen_trv", "heat", {"temperature": 20.0})
    await hass.async_block_till_done()
    assert attribute() == []


async def test_a_room_in_an_off_block_is_off_not_auto(
    hass: HomeAssistant, setup_house: Setup
) -> None:
    """No override, but the plan itself says off: the climate must not claim auto."""
    await setup_house()
    room = hass.states.get("climate.bathroom")
    assert room is not None
    assert room.state == "auto"

    hass.states.async_set("schedule.bathroom", "on", {"temperature": 0})
    await hass.async_block_till_done()
    room = hass.states.get("climate.bathroom")
    assert room is not None
    assert room.state == "off"
    assert room.attributes["mode"] == "off"

    hass.states.async_set("schedule.bathroom", "on", {"temperature": 19.0})
    await hass.async_block_till_done()
    room = hass.states.get("climate.bathroom")
    assert room is not None
    assert room.state == "auto"
    assert room.attributes["mode"] == "schedule"
