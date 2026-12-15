"""Tests for the provisioning: rooms the integration creates by itself for new thermostats."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.tado_x_matter_pro.const import CONF_THERMOSTATS, SUBENTRY_ROOM
from custom_components.tado_x_matter_pro.store import HeatingStore
from tests.python.conftest import HOUSE_OPTIONS, house_entry

type Setup = Callable[..., Awaitable[MockConfigEntry]]


async def advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


def add_matter_trv(
    hass: HomeAssistant,
    matter_entry: MockConfigEntry,
    uid: str,
    object_id: str,
    *,
    manufacturer: str = "tado°",
    area: str | None = None,
) -> str:
    """Register a thermostat as the Matter integration would after commissioning."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=matter_entry.entry_id,
        identifiers={("matter", uid)},
        manufacturer=manufacturer,
        name=object_id,
    )
    if area is not None:
        area_id = ar.async_get(hass).async_get_or_create(area).id
        dr.async_get(hass).async_update_device(device.id, area_id=area_id)
    entity = er.async_get(hass).async_get_or_create(
        "climate", "matter", uid, device_id=device.id, suggested_object_id=object_id
    )
    return entity.entity_id


@pytest.fixture
def matter_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A Matter entry to hang the commissioned thermostats on."""
    entry = MockConfigEntry(domain="matter")
    entry.add_to_hass(hass)
    return entry


def rooms(entry: MockConfigEntry) -> dict[str, dict[str, Any]]:
    """The entry's rooms by title."""
    return {
        subentry.title: dict(subentry.data)
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_ROOM
    }


async def test_a_thermostat_commissioned_later_gets_a_room(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A tado X climate entity appearing over Matter becomes a room by itself."""
    entry = await setup_house()
    before = len(rooms(entry))
    entity_id = add_matter_trv(hass, matter_entry, "uid-hallway", "hallway_trv", area="Hallway")
    await hass.async_block_till_done()
    await advance(hass, freezer, 5)
    found = rooms(entry)
    assert len(found) == before + 1
    assert found["Hallway"][CONF_THERMOSTATS] == [entity_id]
    # nothing pinned: the room follows schedule.hallway by convention
    assert "schedule" not in found["Hallway"]


async def test_a_thermostat_without_an_area_is_named_after_its_device(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """No area assigned: the device name is a better room title than the entity id."""
    entry = await setup_house()
    add_matter_trv(hass, matter_entry, "uid-garage", "garage_trv")
    await advance(hass, freezer, 5)
    assert "garage_trv" in rooms(entry)


async def test_a_thermostat_present_at_startup_gets_a_room_in_the_first_scan(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Commissioned while the integration was not watching: the startup scan catches it."""
    entity_id = add_matter_trv(hass, matter_entry, "uid-attic", "attic_trv", area="Attic")
    entry = await setup_house()
    await advance(hass, freezer, 35)
    found = rooms(entry)
    assert found["Attic"][CONF_THERMOSTATS] == [entity_id]


async def test_no_room_when_the_house_switches_provisioning_off(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The house settings can switch the whole mechanism off."""
    options = {**HOUSE_OPTIONS, "auto_rooms": False}
    entry = await setup_house(house_entry(options=options))
    add_matter_trv(hass, matter_entry, "uid-hallway", "hallway_trv")
    await advance(hass, freezer, 35)
    assert len(rooms(entry)) == 2  # kitchen and bathroom, nothing more


async def test_a_deleted_room_is_not_resurrected(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Once provisioned stays provisioned: deleting the room is a decision, not a mistake."""
    entry = await setup_house()
    add_matter_trv(hass, matter_entry, "uid-hallway", "hallway_trv", area="Hallway")
    await advance(hass, freezer, 5)
    assert "Hallway" in rooms(entry)
    subentry_id = next(s.subentry_id for s in entry.subentries.values() if s.title == "Hallway")
    assert hass.config_entries.async_remove_subentry(entry, subentry_id)
    await hass.async_block_till_done()
    await advance(hass, freezer, 40)
    assert "Hallway" not in rooms(entry)


async def test_climate_that_is_no_tado_or_no_matter_is_ignored(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Other manufacturers and other platforms are left alone."""
    entry = await setup_house()
    before = len(rooms(entry))
    add_matter_trv(hass, matter_entry, "uid-other", "other_trv", manufacturer="Otherbrand")
    er.async_get(hass).async_get_or_create(
        "climate", "some_cloud", "uid-cloud", suggested_object_id="cloud_trv"
    )
    await advance(hass, freezer, 35)
    assert len(rooms(entry)) == before


async def test_a_thermostat_already_in_a_room_is_not_provisioned(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A thermostat a room uses never becomes a second room."""
    entity_id = add_matter_trv(hass, matter_entry, "uid-kitchen", "kitchen_matter_trv")
    entry = await setup_house(
        house_entry(rooms={"Kitchen": {"thermostats": [entity_id], "windows": []}})
    )
    await advance(hass, freezer, 35)
    assert len(rooms(entry)) == 1


async def test_the_provisioned_list_survives_a_reload(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """The store keeps what was provisioned, also after a load without the key."""
    store = HeatingStore(hass)
    await store.async_load(set())
    store.note_provisioned(["uid-a", "uid-b"])
    await store.async_flush()
    again = HeatingStore(hass)
    await again.async_load(set())
    assert again.provisioned() == {"uid-a", "uid-b"}


async def test_a_room_deleted_before_the_first_scan_is_not_resurrected(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Assignments are recorded at setup, so a deletion before the first scan is final."""
    entity_id = add_matter_trv(hass, matter_entry, "uid-den", "den_trv", area="Den")
    entry = await setup_house(
        house_entry(rooms={"Den": {"thermostats": [entity_id], "windows": []}})
    )
    subentry_id = next(s.subentry_id for s in entry.subentries.values() if s.title == "Den")
    assert hass.config_entries.async_remove_subentry(entry, subentry_id)
    await hass.async_block_till_done()
    await advance(hass, freezer, 40)
    assert "Den" not in rooms(entry)


async def test_a_disabled_thermostat_gets_a_room_once_enabled(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Enabling a thermostat is a registry update, not a create; the scan must still run."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=matter_entry.entry_id,
        identifiers={("matter", "uid-attic")},
        manufacturer="tado°",
        name="attic_trv",
    )
    area_id = ar.async_get(hass).async_get_or_create("Attic").id
    dr.async_get(hass).async_update_device(device.id, area_id=area_id)
    entity = er.async_get(hass).async_get_or_create(
        "climate",
        "matter",
        "uid-attic",
        device_id=device.id,
        suggested_object_id="attic_trv",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    entry = await setup_house()
    await advance(hass, freezer, 35)
    assert "Attic" not in rooms(entry)
    er.async_get(hass).async_update_entity(entity.entity_id, disabled_by=None)
    await hass.async_block_till_done()
    await advance(hass, freezer, 5)
    assert rooms(entry)["Attic"][CONF_THERMOSTATS] == [entity.entity_id]


async def test_assignments_are_remembered_while_provisioning_is_off(
    hass: HomeAssistant,
    setup_house: Setup,
    matter_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Recording does not depend on auto_rooms, or a deleted room returns when it is enabled."""
    entity_id = add_matter_trv(hass, matter_entry, "uid-den", "den_trv", area="Den")
    options = {**HOUSE_OPTIONS, "auto_rooms": False}
    entry = await setup_house(
        house_entry(rooms={"Den": {"thermostats": [entity_id], "windows": []}}, options=options)
    )
    await advance(hass, freezer, 35)
    assert len(rooms(entry)) == 1
    subentry_id = next(s.subentry_id for s in entry.subentries.values() if s.title == "Den")
    assert hass.config_entries.async_remove_subentry(entry, subentry_id)
    await hass.async_block_till_done()
    hass.config_entries.async_update_entry(entry, options=HOUSE_OPTIONS)
    await hass.async_block_till_done()
    await advance(hass, freezer, 40)
    assert "Den" not in rooms(entry)
