"""Rooms the integration creates by itself for tado X thermostats no room uses yet.

A thermostat commissioned into Home Assistant over Matter should heat by the plan without
anyone clicking through a flow first: once it shows up as a climate entity, the provisioning
adds a room for it, named after its area. The room pins no schedule; it follows
`schedule.<room name>` whenever that helper exists. Thermostats once seen are remembered in
the store, so deleting a room does not resurrect it, and the whole mechanism can be switched
off in the house settings.
"""

from __future__ import annotations

from datetime import datetime
import logging
from types import MappingProxyType

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_call_later

from .const import CONF_AUTO_ROOMS, CONF_THERMOSTATS, SUBENTRY_ROOM
from .store import HeatingStore

_LOGGER = logging.getLogger(__name__)

# Newly commissioned thermostats are provisioned once their entities are registered. At startup
# the first scan waits for the Matter integration to have registered its devices.
SCAN_DELAY = 30  # seconds after the provisioning started


def _is_tado_thermostat(hass: HomeAssistant, entity: er.RegistryEntry) -> bool:
    """Whether the entity is a tado thermostat's climate, connected over Matter."""
    if entity.domain != "climate" or entity.platform != "matter":
        return False
    if entity.disabled_by is not None or entity.device_id is None:
        return False
    device = dr.async_get(hass).async_get(entity.device_id)
    if device is None or isinstance(device, dr.ChildDeviceEntry):
        return False
    return device.manufacturer is not None and "tado" in device.manufacturer.lower()


def _room_name(hass: HomeAssistant, entity: er.RegistryEntry) -> str:
    """Name the room after the thermostat's area, else after the thermostat."""
    device = dr.async_get(hass).async_get(entity.device_id) if entity.device_id else None
    area_id = entity.area_id or (device.area_id if device else None)
    if area_id and (area := ar.async_get(hass).async_get_area(area_id)):
        return area.name
    if device is not None and device.name_by_user:
        return device.name_by_user
    if device is not None and device.name:
        return device.name
    return entity.name or entity.original_name or entity.entity_id


def _assigned_thermostats(entry: ConfigEntry) -> set[str]:
    """Every thermostat entity id already in a room."""
    return {
        thermostat
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_ROOM
        for thermostat in subentry.data.get(CONF_THERMOSTATS, [])
    }


class Provisioner:
    """Watches for tado X thermostats and creates their rooms."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, store: HeatingStore) -> None:
        """Watch the entity registry for newly commissioned thermostats."""
        self.hass = hass
        self.entry = entry
        self.store = store
        # Assigned thermostats count as seen from the first moment, not from the first scan:
        # a room deleted before that scan would otherwise be recreated.
        self._record_assigned()
        entry.async_on_unload(
            hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry_updated)
        )

    @callback
    def async_start(self) -> None:
        """Provision what is already there once the integrations have loaded, then live."""
        cancel = async_call_later(self.hass, SCAN_DELAY, self._scan)
        self.entry.async_on_unload(cancel)

    def _enabled(self) -> bool:
        return bool(self.entry.options.get(CONF_AUTO_ROOMS, True))

    @callback
    def _on_registry_updated(self, event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        """Scan when an entity appears; a fresh commissioning registers several."""
        action = event.data.get("action")
        changes = event.data.get("changes")
        if action == "create" or (
            # Enabling a disabled thermostat is an update, not a create.
            action == "update" and isinstance(changes, dict) and "disabled_by" in changes
        ):
            self._scan()

    def _matter_climates(self) -> list[er.RegistryEntry]:
        """Every climate entity the Matter integration provides, commissioned tado or not."""
        return [
            entity
            for entity in er.async_get(self.hass).entities.values()
            if entity.domain == "climate" and entity.platform == "matter"
        ]

    def _unseen_assigned(self, provisioned: set[str]) -> list[str]:
        """Return the unique ids of assigned thermostats not yet marked as seen.

        Assigned thermostats count as seen too: a room deleted by hand stays deleted.
        """
        registry = er.async_get(self.hass)
        seen: list[str] = []
        for subentry in self.entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_ROOM:
                continue
            for thermostat in subentry.data.get(CONF_THERMOSTATS, []):
                assigned_entry = registry.async_get(thermostat)
                if assigned_entry is not None and assigned_entry.unique_id not in provisioned:
                    seen.append(assigned_entry.unique_id)
                    provisioned.add(assigned_entry.unique_id)
        return seen

    def _provision(self, entity: er.RegistryEntry) -> None:
        """Create the room for one thermostat and remember it as seen."""
        name = _room_name(self.hass, entity)
        _LOGGER.info("Provisioning a room for %s as %s", entity.entity_id, name)
        self.hass.config_entries.async_add_subentry(
            self.entry,
            ConfigSubentry(
                data=MappingProxyType({CONF_THERMOSTATS: [entity.entity_id]}),
                subentry_type=SUBENTRY_ROOM,
                title=name,
                unique_id=entity.unique_id,
            ),
        )
        self.store.note_provisioned([entity.unique_id])

    def _record_assigned(self) -> None:
        """Remember thermostats a room already uses, so deleting that room is final.

        This is not gated on the provisioning being enabled: a room deleted while automatic
        creation was off must not return when it is switched on.
        """
        provisioned = self.store.provisioned()
        seen = self._unseen_assigned(provisioned)
        if seen:
            self.store.note_provisioned(seen)

    @callback
    def _scan(self, _now: datetime | None = None) -> None:
        """Create rooms for unassigned tado X thermostats not seen before."""
        self._record_assigned()
        if not self._enabled():
            return
        candidates = self._matter_climates()
        if not candidates:
            # No thermostats connected over Matter at all: nothing to scan.
            return
        assigned = _assigned_thermostats(self.entry)
        provisioned = self.store.provisioned()
        for entity in candidates:
            if not _is_tado_thermostat(self.hass, entity):
                continue
            if entity.unique_id in provisioned or entity.entity_id in assigned:
                continue
            self._provision(entity)
