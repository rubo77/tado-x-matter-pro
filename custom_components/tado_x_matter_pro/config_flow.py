"""Config flow (the house), options flow and the room subentry flow."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.selector import (
    BooleanSelector,
    DurationSelector,
    DurationSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
import probatio as vol

from .const import (
    CONF_AUTO_ROOMS,
    CONF_BOOST_DURATION,
    CONF_BOOST_TEMPERATURE,
    CONF_CLOSE_DELAY,
    CONF_DEMAND,
    CONF_DEMAND_THRESHOLD,
    CONF_FROST_TEMPERATURE,
    CONF_IDLE_SENSORS,
    CONF_NOTIFY,
    CONF_ONLY_BELOW,
    CONF_OPEN_DELAY,
    CONF_OUTDOOR_SENSOR,
    CONF_REMIND_AFTER,
    CONF_ROOM_SENSOR,
    CONF_SCHEDULE,
    CONF_THERMOSTATS,
    CONF_WINDOWS,
    DEFAULT_BOOST_MINUTES,
    DEFAULT_BOOST_TEMPERATURE,
    DEFAULT_CLOSE_DELAY_MINUTES,
    DEFAULT_DEMAND_THRESHOLD,
    DEFAULT_FROST_TEMPERATURE,
    DEFAULT_OPEN_DELAY_SECONDS,
    DEFAULT_REMIND_AFTER_MINUTES,
    DOMAIN,
    MAX_TEMPERATURE,
    MIN_TEMPERATURE,
    SECTION_BOOST,
    SECTION_REMINDER,
    SECTION_WINDOW,
    SUBENTRY_ROOM,
    TITLE,
)

CONF_NAME = "name"


def _temperature(minimum: float = MIN_TEMPERATURE, maximum: float = MAX_TEMPERATURE) -> Any:
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=0.5,
            unit_of_measurement="°C",
            mode=NumberSelectorMode.BOX,
        )
    )


def _device_min_temperature(hass: HomeAssistant) -> float:
    """Return the lowest minimum temperature a Matter thermostat reports, 5 degrees at most.

    The devices tell their own limit, so a firmware update that lowers it widens
    what the frost temperature may be without a code change. No thermostat yet:
    the hardware floor of the tado X.
    """
    registry = er.async_get(hass)
    minimums = [MIN_TEMPERATURE]
    for entity in registry.entities.values():
        if entity.domain != "climate" or entity.platform != "matter":
            continue
        state = hass.states.get(entity.entity_id)
        low = state.attributes.get("min_temp") if state else None
        if low is not None:
            minimums.append(float(low))
    return min(minimums)


def _house_schema(hass: HomeAssistant, options: Mapping[str, Any]) -> vol.Schema:
    boost = options.get(SECTION_BOOST, {})
    reminder = options.get(SECTION_REMINDER, {})
    # send_message needs a notify entity as its target; it cannot be one of these.
    notify = sorted(
        f"notify.{name}"
        for name in hass.services.async_services_for_domain("notify")
        if name != "send_message"
    )
    reminder_fields: dict[Any, Any] = {
        vol.Optional(
            CONF_OUTDOOR_SENSOR,
            description={"suggested_value": reminder.get(CONF_OUTDOOR_SENSOR)},
        ): EntitySelector(EntitySelectorConfig(domain="sensor", device_class="temperature")),
        vol.Optional(
            CONF_ONLY_BELOW, description={"suggested_value": reminder.get(CONF_ONLY_BELOW)}
        ): _temperature(-20, 30),
        vol.Optional(CONF_NOTIFY, default=reminder.get(CONF_NOTIFY, [])): SelectSelector(
            SelectSelectorConfig(
                options=notify, multiple=True, custom_value=True, mode=SelectSelectorMode.DROPDOWN
            )
        ),
    }
    return vol.Schema(
        {
            vol.Optional(
                CONF_IDLE_SENSORS, default=options.get(CONF_IDLE_SENSORS, [])
            ): EntitySelector(
                EntitySelectorConfig(domain=["input_boolean", "binary_sensor"], multiple=True)
            ),
            vol.Optional(
                CONF_FROST_TEMPERATURE,
                default=options.get(CONF_FROST_TEMPERATURE, DEFAULT_FROST_TEMPERATURE),
            ): _temperature(_device_min_temperature(hass), 12),
            vol.Optional(
                CONF_DEMAND_THRESHOLD,
                default=options.get(CONF_DEMAND_THRESHOLD, DEFAULT_DEMAND_THRESHOLD),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=1, max=100, step=1, unit_of_measurement="%", mode=NumberSelectorMode.BOX
                )
            ),
            vol.Optional(
                CONF_AUTO_ROOMS,
                default=options.get(CONF_AUTO_ROOMS, True),
            ): BooleanSelector(),
            vol.Required(SECTION_BOOST): section(
                vol.Schema(
                    {
                        vol.Optional(
                            CONF_BOOST_TEMPERATURE,
                            default=boost.get(CONF_BOOST_TEMPERATURE, DEFAULT_BOOST_TEMPERATURE),
                        ): _temperature(),
                        vol.Optional(
                            CONF_BOOST_DURATION,
                            default=boost.get(
                                CONF_BOOST_DURATION, {"minutes": DEFAULT_BOOST_MINUTES}
                            ),
                        ): DurationSelector(DurationSelectorConfig()),
                    }
                ),
                {"collapsed": True},
            ),
            vol.Required(SECTION_REMINDER): section(
                vol.Schema(reminder_fields), {"collapsed": True}
            ),
        }
    )


def _validate_house(user_input: Mapping[str, Any]) -> dict[str, str]:
    reminder = user_input.get(SECTION_REMINDER) or {}
    if reminder.get(CONF_ONLY_BELOW) is not None and not reminder.get(CONF_OUTDOOR_SENSOR):
        return {"base": "only_below_needs_outdoor_sensor"}
    return {}


class TadoXMatterProConfigFlow(ConfigFlow, domain=DOMAIN):
    """Single-instance config flow: one house per Home Assistant."""

    VERSION = 1
    MINOR_VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the house settings; rooms are added afterwards as subentries."""
        errors = _validate_house(user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            return self.async_create_entry(title=TITLE, data={}, options=user_input)
        return self.async_show_form(
            step_id="user", data_schema=_house_schema(self.hass, user_input or {}), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(_config_entry: ConfigEntry) -> HouseOptionsFlow:
        """Return the options flow for the house settings."""
        return HouseOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls,
        config_entry: ConfigEntry,  # noqa: ARG003 – the same for every entry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Rooms are subentries."""
        return {SUBENTRY_ROOM: RoomSubentryFlow}


class HouseOptionsFlow(OptionsFlow):
    """Change the house settings."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show and save the house settings."""
        errors = _validate_house(user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=_house_schema(self.hass, user_input or self.config_entry.options),
            errors=errors,
        )


class RoomSubentryFlow(ConfigSubentryFlow):
    """Add or change a room: thermostats, schedule, windows, room sensor, delays; then demand."""

    def __init__(self) -> None:
        """Start without a room; the first step fills it in."""
        super().__init__()
        self._title = ""
        self._room: dict[str, Any] = {}
        self._reconfiguring = False

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Add a room."""
        return await self._async_room_step("user", user_input, {})

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a room."""
        subentry = self._get_reconfigure_subentry()
        current = {**subentry.data, CONF_NAME: subentry.title}
        return await self._async_room_step("reconfigure", user_input, current)

    async def _async_room_step(
        self, step_id: str, user_input: dict[str, Any] | None, current: Mapping[str, Any]
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._validate(user_input, step_id)
            if not errors:
                if not user_input.get(CONF_SCHEDULE):
                    # No schedule pinned: the room follows schedule.<room name> by convention.
                    user_input.pop(CONF_SCHEDULE, None)
                self._title = (user_input.pop(CONF_NAME, "") or "").strip() or self._default_name(
                    user_input[CONF_THERMOSTATS]
                )
                self._room = user_input
                self._reconfiguring = step_id == "reconfigure"
                return await self.async_step_demand()
            current = user_input
        return self.async_show_form(
            step_id=step_id,
            data_schema=_room_schema(current, self._room_thermostats()),
            errors=errors,
        )

    def _room_thermostats(self) -> list[str]:
        """Return this integration's own room thermostats: never a room's thermostat."""
        registry = er.async_get(self.hass)
        return [
            e.entity_id
            for e in er.async_entries_for_config_entry(registry, self._get_entry().entry_id)
            if e.domain == "climate"
        ]

    async def async_step_demand(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Optionally, per thermostat, an entity that says how much it heats."""
        thermostats: list[str] = self._room[CONF_THERMOSTATS]
        # Fields are thermostat_1, thermostat_2, …: fixed keys, so their labels can be translated
        # strings that show the thermostat's name (placeholders) instead of its entity id.
        fields = {f"thermostat_{i}": t for i, t in enumerate(thermostats, start=1)}
        errors: dict[str, str] = {}
        if user_input is None:
            stored = (
                self._get_reconfigure_subentry().data.get(CONF_DEMAND, {})
                if self._reconfiguring
                else {}
            )
            current = {t: stored[t] for t in thermostats if t in stored}
        else:
            current = {fields[k]: v for k, v in user_input.items() if k in fields and v}
            by_thermostat = {t: k for k, t in fields.items()}
            errors = {by_thermostat[t]: e for t, e in self._validate_demand(current).items()}
            if not errors:
                data = {**self._room, CONF_DEMAND: current}
                if self._reconfiguring:
                    return self.async_update_and_abort(
                        self._get_entry(),
                        self._get_reconfigure_subentry(),
                        title=self._title,
                        data=data,
                    )
                return self.async_create_entry(title=self._title, data=data)
        schema = vol.Schema(
            {
                vol.Optional(key, description={"suggested_value": current.get(t)}): EntitySelector(
                    EntitySelectorConfig(domain=["sensor", "binary_sensor"])
                )
                for key, t in fields.items()
            }
        )
        placeholders: dict[str, str] = {}
        for key, t in fields.items():
            state = self.hass.states.get(t)
            placeholders[key] = state.name if state else t
            placeholders[f"{key}_entity"] = t
        return self.async_show_form(
            step_id="demand",
            data_schema=schema,
            errors=errors,
            description_placeholders=placeholders,
        )

    def _validate_demand(self, demand: Mapping[str, str]) -> dict[str, str]:
        """Check that demand sensors report a number; unknown and unavailable pass for now."""
        errors: dict[str, str] = {}
        for thermostat, entity_id in demand.items():
            state = self.hass.states.get(entity_id)
            if (
                entity_id.startswith("sensor.")
                and state is not None
                and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            ):
                try:
                    float(state.state)
                except ValueError:
                    errors[thermostat] = "demand_not_numeric"
        return errors

    def _validate(self, user_input: Mapping[str, Any], step_id: str) -> dict[str, str]:
        thermostats = set(user_input.get(CONF_THERMOSTATS, []))
        if not thermostats:
            return {CONF_THERMOSTATS: "no_thermostats"}
        if thermostats & set(self._room_thermostats()):
            return {CONF_THERMOSTATS: "room_thermostat"}
        own = self._get_reconfigure_subentry().subentry_id if step_id == "reconfigure" else None
        for subentry in self._get_entry().subentries.values():
            if subentry.subentry_id == own:
                continue
            if thermostats & set(subentry.data.get(CONF_THERMOSTATS, [])):
                return {CONF_THERMOSTATS: "thermostat_in_other_room"}
        return {}

    def _default_name(self, thermostats: list[str]) -> str:
        """Name the room after the area of the first thermostat, else after the thermostat."""
        entity_id = thermostats[0]
        entry = er.async_get(self.hass).async_get(entity_id)
        area_id = entry.area_id if entry else None
        if entry and area_id is None and entry.device_id:
            device = dr.async_get(self.hass).async_get(entry.device_id)
            area_id = device.area_id if device else None
        if area_id and (area := ar.async_get(self.hass).async_get_area(area_id)):
            return area.name
        state = self.hass.states.get(entity_id)
        return state.name if state else entity_id


def _room_schema(current: Mapping[str, Any], exclude: list[str]) -> vol.Schema:
    window = current.get(SECTION_WINDOW, {})

    def suggested(key: str) -> dict[str, Any]:
        return {"suggested_value": current.get(key)}

    return vol.Schema(
        {
            vol.Optional(CONF_NAME, description=suggested(CONF_NAME)): TextSelector(),
            vol.Required(CONF_THERMOSTATS, description=suggested(CONF_THERMOSTATS)): (
                EntitySelector(
                    EntitySelectorConfig(domain="climate", multiple=True, exclude_entities=exclude)
                )
            ),
            vol.Optional(CONF_SCHEDULE, description=suggested(CONF_SCHEDULE)): EntitySelector(
                EntitySelectorConfig(domain="schedule")
            ),
            vol.Optional(CONF_WINDOWS, default=list(current.get(CONF_WINDOWS, []))): (
                EntitySelector(EntitySelectorConfig(domain="binary_sensor", multiple=True))
            ),
            vol.Optional(CONF_ROOM_SENSOR, description=suggested(CONF_ROOM_SENSOR)): (
                EntitySelector(EntitySelectorConfig(domain="sensor", device_class="temperature"))
            ),
            vol.Required(SECTION_WINDOW): section(
                vol.Schema(
                    {
                        vol.Optional(
                            CONF_OPEN_DELAY,
                            default=window.get(
                                CONF_OPEN_DELAY, {"seconds": DEFAULT_OPEN_DELAY_SECONDS}
                            ),
                        ): DurationSelector(DurationSelectorConfig(enable_second=True)),
                        vol.Optional(
                            CONF_CLOSE_DELAY,
                            default=window.get(
                                CONF_CLOSE_DELAY, {"minutes": DEFAULT_CLOSE_DELAY_MINUTES}
                            ),
                        ): DurationSelector(DurationSelectorConfig(enable_second=True)),
                        vol.Optional(
                            CONF_REMIND_AFTER,
                            default=window.get(CONF_REMIND_AFTER, DEFAULT_REMIND_AFTER_MINUTES),
                        ): NumberSelector(
                            NumberSelectorConfig(
                                min=0,
                                max=720,
                                step=5,
                                unit_of_measurement="min",
                                mode=NumberSelectorMode.BOX,
                            )
                        ),
                    }
                ),
                {"collapsed": True},
            ),
        }
    )
