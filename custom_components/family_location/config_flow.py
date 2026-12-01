"""Family Location configuration flow.

- The main entry is the «circle» (e.g. «Family»). When creating it you can pick the Home Assistant persons
  in it, and «Home» is added as the first place.
- Each member and each place is a subentry: they are added, edited and removed from the integration page
  with «Add member» and «Add place».
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import ATTR_LATITUDE, ATTR_LONGITUDE, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import slugify

from . import geocode, messages
from .const import (
    CONF_ADDRESS,
    CONF_DRIVING_SPEED,
    CONF_ENTITY,
    CONF_LOCATION,
    CONF_LOW_BATTERY,
    CONF_MAX_ACCURACY,
    CONF_MOVING_SPEED,
    CONF_NOTIFY,
    CONF_NOTIFY_ARRIVE,
    CONF_NOTIFY_BATTERY,
    CONF_NOTIFY_LEAVE,
    CONF_INSTANT,
    CONF_NOTIFY_SELF,
    CONF_NOTIFY_SPEEDING,
    CONF_NOTIFY_TRIPS,
    CONF_RADIUS,
    CONF_RECEIVE_ALERTS,
    CONF_RECIPIENTS,
    CONF_REVERSE_GEOCODE,
    CONF_TIME_FORMAT,
    CONF_UNITS,
    KM_PER_MILE,
    UNITS,
    UNITS_AUTO,
    CONF_TAP_ACTION,
    CONF_TAP_TARGET,
    TAP_ACTIONS,
    TAP_DASHBOARD,
    TAP_GOOGLE_MAPS,
    TAP_URL,
    TEXT_PREFIX,
    CONF_USE_NOMINATIM,
    CONF_NOMINATIM_URL,
    CONF_SHOW_ZONES,
    CONF_SAFETY_RECIPIENTS,
    CONF_SPEED_LIMIT,
    CONF_HIGHWAY_SPEED_LIMIT,
    CONF_START_DISTANCE,
    CONF_STOP_MINUTES,
    CONF_WATCH,
    CONF_ZONE,
    DEFAULT_DRIVING_SPEED,
    DEFAULT_LOW_BATTERY,
    DEFAULT_MAX_ACCURACY,
    DEFAULT_MOVING_SPEED,
    DEFAULT_RADIUS,
    DEFAULT_START_DISTANCE,
    DEFAULT_STOP_MINUTES,
    DOMAIN,
    SUBENTRY_MEMBER,
    SUBENTRY_PLACE,
    TIME_12H,
    TIME_24H,
)

CONF_MEMBERS = "members"
CONF_ADD_HOME = "add_home"
SKIP_NOTIFY = {"send_message", "persistent_notification", "notify"}


# ---------------------------------------------------------------------- helpers
def notify_services(hass: HomeAssistant) -> list[str]:
    services = hass.services.async_services_for_domain("notify")
    return sorted(f"notify.{name}" for name in services if name not in SKIP_NOTIFY)


def detect_notify(hass: HomeAssistant, entity_id: str) -> list[str]:
    """notify.mobile_app_* service of a person's or tracker's phone, when it can be inferred."""
    trackers = [entity_id]
    if entity_id.startswith("person."):
        state = hass.states.get(entity_id)
        trackers = list(state.attributes.get("device_trackers") or []) if state else []
    ent_reg, dev_reg = er.async_get(hass), dr.async_get(hass)
    found: list[str] = []
    for tracker in trackers:
        entry = ent_reg.async_get(tracker)
        if entry is None or entry.platform != "mobile_app" or not entry.device_id:
            continue
        device = dev_reg.async_get(entry.device_id)
        if device is None:
            continue
        for name in (device.name, device.name_by_user):
            if name and hass.services.has_service("notify", f"mobile_app_{slugify(name)}"):
                found.append(f"notify.mobile_app_{slugify(name)}")
                break
    return list(dict.fromkeys(found))


def friendly_name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    if state is not None and state.name:
        return str(state.name)
    return entity_id.split(".", 1)[-1].replace("_", " ").title()


def member_options(entry: ConfigEntry) -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(value=sub.subentry_id, label=sub.title)
        for sub in entry.subentries.values() if sub.subentry_type == SUBENTRY_MEMBER
    ]


def _member_data(hass: HomeAssistant, entity_id: str) -> ConfigSubentryData:
    return ConfigSubentryData(
        subentry_type=SUBENTRY_MEMBER,
        title=friendly_name(hass, entity_id),
        data={CONF_ENTITY: entity_id, CONF_NOTIFY: detect_notify(hass, entity_id),
              CONF_RECEIVE_ALERTS: True, CONF_SPEED_LIMIT: 0},
        unique_id=entity_id,
    )


def _number(minimum: float, maximum: float, step: float, unit: str) -> selector.NumberSelector:
    return selector.NumberSelector(selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=step, unit_of_measurement=unit, mode=selector.NumberSelectorMode.BOX))


def _speed_shown(kmh: float, imperial: bool) -> float:
    """A stored speed (km/h) as shown in a form: km/h, or whole mph."""
    return round(float(kmh) / KM_PER_MILE) if imperial else float(kmh)


def _speed_stored(value: Any, imperial: bool, previous_kmh: float | None = None) -> float:
    """A speed typed in a form, back in km/h. An mph value left as shown keeps the exact stored km/h, so
    saving a form without touching it doesn't drift the setting through rounding."""
    value = float(value or 0)
    if not imperial:
        return value
    if previous_kmh is not None and value == _speed_shown(previous_kmh, True):
        return float(previous_kmh)
    return round(value * KM_PER_MILE, 2)


def _speed_number(metric_min: float, metric_max: float, imperial_min: float, imperial_max: float, step: float,
                  imperial: bool) -> selector.NumberSelector:
    if imperial:   # step 1: a limit set in km/h (e.g. 100) shows as an mph value that isn't a multiple of 5
        return _number(imperial_min, imperial_max, 1, "mph")
    return _number(metric_min, metric_max, step, "km/h")


def _multi_select(options: list[Any], custom: bool = False) -> selector.SelectSelector:
    return selector.SelectSelector(selector.SelectSelectorConfig(
        options=options, multiple=True, custom_value=custom, mode=selector.SelectSelectorMode.DROPDOWN))


# ---------------------------------------------------------------------- circle
class FamilyLocationConfigFlow(ConfigFlow, domain=DOMAIN):
    """Creates a circle."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            subentries = [_member_data(self.hass, ent) for ent in user_input.get(CONF_MEMBERS) or []]
            if user_input.get(CONF_ADD_HOME) and self.hass.states.get("zone.home") is not None:
                subentries.append(ConfigSubentryData(
                    subentry_type=SUBENTRY_PLACE,
                    title="Casa" if self.hass.config.language.startswith("es") else "Home",
                    data={CONF_ZONE: "zone.home", CONF_NOTIFY_ARRIVE: True, CONF_NOTIFY_LEAVE: True, CONF_INSTANT: True,
                          CONF_WATCH: [], CONF_RECIPIENTS: []},
                    unique_id=None,
                ))
            return self.async_create_entry(title=user_input[CONF_NAME], data={}, options=default_options(),
                                           subentries=subentries)

        persons = sorted(self.hass.states.async_entity_ids("person"))
        spanish = (self.hass.config.language or "").startswith("es")
        schema = vol.Schema({
            vol.Required(CONF_NAME, default="Familia" if spanish else "Family"): selector.TextSelector(),
            vol.Optional(CONF_MEMBERS, default=persons): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["person", "device_tracker"], multiple=True)),
            vol.Optional(CONF_ADD_HOME, default=True): selector.BooleanSelector(),
        })
        return self.async_show_form(step_id="user", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return FamilyLocationOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_MEMBER: MemberSubentryFlow, SUBENTRY_PLACE: PlaceSubentryFlow}


def default_options() -> dict[str, Any]:
    return {
        CONF_NOTIFY_SPEEDING: True,
        CONF_NOTIFY_BATTERY: True,
        CONF_NOTIFY_TRIPS: False,
        CONF_NOTIFY_SELF: False,
        CONF_TIME_FORMAT: TIME_24H,
        CONF_UNITS: UNITS_AUTO,
        CONF_TAP_ACTION: TAP_GOOGLE_MAPS,
        CONF_TAP_TARGET: "",
        CONF_USE_NOMINATIM: True,
        CONF_NOMINATIM_URL: "",
        CONF_REVERSE_GEOCODE: True,
        CONF_SHOW_ZONES: True,
        CONF_SAFETY_RECIPIENTS: [],
        CONF_LOW_BATTERY: DEFAULT_LOW_BATTERY,
        CONF_MOVING_SPEED: DEFAULT_MOVING_SPEED,
        CONF_DRIVING_SPEED: DEFAULT_DRIVING_SPEED,
        CONF_STOP_MINUTES: DEFAULT_STOP_MINUTES,
        CONF_START_DISTANCE: DEFAULT_START_DISTANCE,
        CONF_MAX_ACCURACY: DEFAULT_MAX_ACCURACY,
    }


class FamilyLocationOptionsFlow(OptionsFlow):
    """General options (alerts, trip detection, privacy) and custom notification texts."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["general", "texts"])

    async def async_step_general(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        stored = {**default_options(), **self.config_entry.options}
        # the speeds are shown (and typed) in the units in use when the form opened
        imperial = messages.uses_imperial(self.hass, self.config_entry.options)
        if user_input is not None:
            url = (user_input.get(CONF_NOMINATIM_URL) or "").strip()
            action = user_input.get(CONF_TAP_ACTION, TAP_GOOGLE_MAPS)
            target = (user_input.get(CONF_TAP_TARGET) or "").strip()
            if url and not url.lower().startswith(("http://", "https://")):
                errors[CONF_NOMINATIM_URL] = "invalid_url"
            if action == TAP_DASHBOARD and not target.startswith("/"):
                errors[CONF_TAP_TARGET] = "invalid_dashboard"
            elif action == TAP_URL and (":" not in target or target.startswith("/")):
                errors[CONF_TAP_TARGET] = "invalid_tap_url"
            if not errors:
                speeds = {key: _speed_stored(user_input[key], imperial, stored[key])
                          for key in (CONF_MOVING_SPEED, CONF_DRIVING_SPEED)}
                # the custom texts live in the same options: keep them
                return self.async_create_entry(data={**self.config_entry.options, **user_input, **speeds,
                                                     CONF_NOMINATIM_URL: url, CONF_TAP_TARGET: target})
        opts = {**stored, **{key: _speed_shown(stored[key], imperial)
                             for key in (CONF_MOVING_SPEED, CONF_DRIVING_SPEED)}, **(user_input or {})}
        members = member_options(self.config_entry)
        fields: dict[Any, Any] = {
            vol.Required(CONF_NOTIFY_SPEEDING, default=opts[CONF_NOTIFY_SPEEDING]): selector.BooleanSelector(),
            vol.Required(CONF_NOTIFY_BATTERY, default=opts[CONF_NOTIFY_BATTERY]): selector.BooleanSelector(),
            vol.Required(CONF_LOW_BATTERY, default=opts[CONF_LOW_BATTERY]): _number(5, 50, 1, "%"),
            vol.Required(CONF_NOTIFY_TRIPS, default=opts[CONF_NOTIFY_TRIPS]): selector.BooleanSelector(),
            vol.Optional(CONF_SAFETY_RECIPIENTS, default=[
                m for m in opts[CONF_SAFETY_RECIPIENTS] if m in {o["value"] for o in members}
            ]): _multi_select(members),
            vol.Required(CONF_NOTIFY_SELF, default=opts[CONF_NOTIFY_SELF]): selector.BooleanSelector(),
            vol.Required(CONF_TIME_FORMAT, default=opts[CONF_TIME_FORMAT]): selector.SelectSelector(
                selector.SelectSelectorConfig(options=[TIME_24H, TIME_12H], translation_key=CONF_TIME_FORMAT,
                                              mode=selector.SelectSelectorMode.LIST)),
            vol.Required(CONF_UNITS, default=opts[CONF_UNITS]): selector.SelectSelector(
                selector.SelectSelectorConfig(options=UNITS, translation_key=CONF_UNITS,
                                              mode=selector.SelectSelectorMode.LIST)),
            vol.Required(CONF_TAP_ACTION, default=opts[CONF_TAP_ACTION]): selector.SelectSelector(
                selector.SelectSelectorConfig(options=TAP_ACTIONS, translation_key=CONF_TAP_ACTION,
                                              mode=selector.SelectSelectorMode.LIST)),
            vol.Optional(CONF_TAP_TARGET, description={"suggested_value": opts[CONF_TAP_TARGET] or None}):
                selector.TextSelector(),
            vol.Required(CONF_SHOW_ZONES, default=opts[CONF_SHOW_ZONES]): selector.BooleanSelector(),
            vol.Required(CONF_USE_NOMINATIM, default=opts[CONF_USE_NOMINATIM]): selector.BooleanSelector(),
            vol.Required(CONF_REVERSE_GEOCODE, default=opts[CONF_REVERSE_GEOCODE]): selector.BooleanSelector(),
            vol.Optional(CONF_NOMINATIM_URL, default=opts[CONF_NOMINATIM_URL] or ""): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.URL)),
            vol.Required(CONF_MOVING_SPEED, default=opts[CONF_MOVING_SPEED]):
                _speed_number(3, 30, 2, 19, 1, imperial),
            vol.Required(CONF_DRIVING_SPEED, default=opts[CONF_DRIVING_SPEED]):
                _speed_number(10, 60, 6, 37, 1, imperial),
            vol.Required(CONF_STOP_MINUTES, default=opts[CONF_STOP_MINUTES]): _number(1, 30, 1, "min"),
            vol.Required(CONF_START_DISTANCE, default=opts[CONF_START_DISTANCE]): _number(100, 2000, 10, "m"),
            vol.Required(CONF_MAX_ACCURACY, default=opts[CONF_MAX_ACCURACY]): _number(20, 2000, 10, "m"),
        }
        return self.async_show_form(step_id="general", data_schema=vol.Schema(fields), errors=errors,
                                    description_placeholders={
                                        "lat": "{latitude}", "lon": "{longitude}",
                                        "url_example": "https://www.openstreetmap.org/?mlat={latitude}&mlon={longitude}",
                                    })

    async def async_step_texts(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A title and a message per notification type; empty fields keep the default text."""
        keys = [f"{TEXT_PREFIX}{ev}_{part}" for ev in messages.CUSTOMIZABLE for part in ("title", "message")]
        errors: dict[str, str] = {}
        if user_input is not None:
            texts = {key: (user_input.get(key) or "").strip() for key in keys}
            errors = {key: "invalid_template" for key, text in texts.items()
                      if text and not messages.valid_template(text)}
            if not errors:
                options = {k: v for k, v in self.config_entry.options.items() if not k.startswith(TEXT_PREFIX)}
                options.update({k: v for k, v in texts.items() if v})
                return self.async_create_entry(data=options)
        current = {**self.config_entry.options, **(user_input or {})}
        fields = {
            vol.Optional(key, description={"suggested_value": current.get(key) or None}): selector.TextSelector()
            for key in keys
        }
        return self.async_show_form(
            step_id="texts", data_schema=vol.Schema(fields), errors=errors,
            description_placeholders={
                "placeholders": ", ".join(f"{{{p}}}" for p in messages.PLACEHOLDERS),
                "example": "«🏡 {name} está en {place}»" if (self.hass.config.language or "").startswith("es")
                else "«🏡 {name} is at {place}»",
            },
        )


# ---------------------------------------------------------------------- member
class MemberSubentryFlow(ConfigSubentryFlow):
    """Adds or edits a member."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form(user_input, None)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form(user_input, self._get_reconfigure_subentry())

    async def _form(self, user_input: dict[str, Any] | None, current: Any) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_entry()
        imperial = messages.uses_imperial(self.hass, entry.options)
        stored = dict(current.data) if current is not None else {}
        if user_input is not None:
            entity = user_input[CONF_ENTITY]
            taken = {s.data.get(CONF_ENTITY) for s in entry.subentries.values()
                     if s.subentry_type == SUBENTRY_MEMBER and (current is None or s.subentry_id != current.subentry_id)}
            if entity in taken:
                errors[CONF_ENTITY] = "already_member"
            else:
                title = (user_input.pop(CONF_NAME, "") or "").strip() or friendly_name(self.hass, entity)
                data = {
                    CONF_ENTITY: entity,
                    CONF_NOTIFY: list(user_input.get(CONF_NOTIFY) or []),
                    CONF_RECEIVE_ALERTS: user_input.get(CONF_RECEIVE_ALERTS, True),
                    CONF_SPEED_LIMIT: _speed_stored(user_input.get(CONF_SPEED_LIMIT), imperial,
                                                    stored.get(CONF_SPEED_LIMIT)),
                    CONF_HIGHWAY_SPEED_LIMIT: _speed_stored(user_input.get(CONF_HIGHWAY_SPEED_LIMIT), imperial,
                                                            stored.get(CONF_HIGHWAY_SPEED_LIMIT)),
                }
                if current is None:
                    return self.async_create_entry(title=title, data=data, unique_id=entity)
                return self.async_update_and_abort(entry, current, title=title, data=data, unique_id=entity)

        values = {**stored, **{key: _speed_shown(stored.get(key) or 0, imperial)
                               for key in (CONF_SPEED_LIMIT, CONF_HIGHWAY_SPEED_LIMIT)}}
        if user_input is not None:
            values.update(user_input)
        notify_choices = notify_services(self.hass)
        default_notify = list(values.get(CONF_NOTIFY) or [])
        schema = vol.Schema({
            vol.Required(CONF_ENTITY, **_default(values.get(CONF_ENTITY))): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["person", "device_tracker"])),
            vol.Optional(CONF_NAME, **_default(current.title if current else None)): selector.TextSelector(),
            vol.Optional(CONF_NOTIFY, default=default_notify): _multi_select(
                sorted(set(notify_choices) | set(default_notify)), custom=True),
            vol.Required(CONF_RECEIVE_ALERTS, default=values.get(CONF_RECEIVE_ALERTS, True)): selector.BooleanSelector(),
            vol.Required(CONF_SPEED_LIMIT, default=values.get(CONF_SPEED_LIMIT, 0)):
                _speed_number(0, 250, 0, 155, 5, imperial),
            vol.Required(CONF_HIGHWAY_SPEED_LIMIT, default=values.get(CONF_HIGHWAY_SPEED_LIMIT, 0)):
                _speed_number(0, 250, 0, 155, 5, imperial),
        })
        step = "user" if current is None else "reconfigure"
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)


def _default(value: Any) -> dict[str, Any]:
    return {"default": value} if value not in (None, "") else {}


# ---------------------------------------------------------------------- place
class PlaceSubentryFlow(ConfigSubentryFlow):
    """Adds or edits a place: by address, on the map or from a Home Assistant zone."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._title = ""
        self._found = ""

    def _current(self) -> Any:
        return self._get_reconfigure_subentry() if self.source == "reconfigure" else None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._step_place(user_input, "user")

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if user_input is None and not self._data:
            current = self._current()
            self._data = dict(current.data)
            self._title = current.title
        return await self._step_place(user_input, "reconfigure")

    async def _step_place(self, user_input: dict[str, Any] | None, step_id: str) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._title = user_input[CONF_NAME].strip()
            address = (user_input.get(CONF_ADDRESS) or "").strip()
            zone = user_input.get(CONF_ZONE) or ""
            radius = float(user_input.get(CONF_RADIUS) or DEFAULT_RADIUS)
            self._data[CONF_ADDRESS] = address
            if zone:
                self._data[CONF_ZONE] = zone
                self._data.pop(CONF_LOCATION, None)
                return await self.async_step_alerts()
            self._data.pop(CONF_ZONE, None)
            previous = self._data.get(CONF_LOCATION)
            options = self._get_entry().options
            if address and (previous is None or address != self._data.get("_geocoded")) \
                    and not options.get(CONF_USE_NOMINATIM, True):
                errors[CONF_ADDRESS] = "geocoding_disabled"
            elif address and (previous is None or address != self._data.get("_geocoded")):
                home = (self.hass.config.latitude, self.hass.config.longitude)
                result = await geocode.geocode(async_get_clientsession(self.hass), address,
                                               self.hass.config.language or "es", near=home,
                                               base_url=options.get(CONF_NOMINATIM_URL))
                if result is None:
                    errors[CONF_ADDRESS] = "address_not_found"
                else:
                    self._found = result.label
                    self._data["_geocoded"] = address
                    self._data[CONF_LOCATION] = {ATTR_LATITUDE: result.latitude, ATTR_LONGITUDE: result.longitude,
                                                 CONF_RADIUS: radius}
            elif previous is None:
                self._data[CONF_LOCATION] = {ATTR_LATITUDE: self.hass.config.latitude,
                                             ATTR_LONGITUDE: self.hass.config.longitude, CONF_RADIUS: radius}
            else:
                self._data[CONF_LOCATION] = {**previous, CONF_RADIUS: radius}
            if not errors:
                return await self.async_step_location()

        radius = (self._data.get(CONF_LOCATION) or {}).get(CONF_RADIUS, DEFAULT_RADIUS)
        schema = vol.Schema({
            vol.Required(CONF_NAME, **_default(self._title)): selector.TextSelector(),
            # suggested (not default) values, so clearing the field really clears it
            vol.Optional(CONF_ADDRESS, description={"suggested_value": self._data.get(CONF_ADDRESS) or None}):
                selector.TextSelector(),
            vol.Optional(CONF_ZONE, description={"suggested_value": self._data.get(CONF_ZONE) or None}):
                selector.EntitySelector(selector.EntitySelectorConfig(domain="zone")),
            vol.Required(CONF_RADIUS, default=radius): _number(30, 5000, 10, "m"),
        })
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)

    async def async_step_location(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Shows the map to confirm or adjust the point and radius."""
        if user_input is not None:
            loc = user_input[CONF_LOCATION]
            self._data[CONF_LOCATION] = {
                ATTR_LATITUDE: loc[ATTR_LATITUDE], ATTR_LONGITUDE: loc[ATTR_LONGITUDE],
                CONF_RADIUS: loc.get(CONF_RADIUS) or self._data[CONF_LOCATION].get(CONF_RADIUS, DEFAULT_RADIUS),
            }
            return await self.async_step_alerts()
        schema = vol.Schema({
            vol.Required(CONF_LOCATION, default=self._data[CONF_LOCATION]): selector.LocationSelector(
                selector.LocationSelectorConfig(radius=True, icon="mdi:map-marker")),
        })
        return self.async_show_form(
            step_id="location", data_schema=schema,
            description_placeholders={"name": self._title, "found": self._found or self._data.get(CONF_ADDRESS) or "—"},
        )

    async def async_step_alerts(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Who is watched at this place and who receives the alerts."""
        entry = self._get_entry()
        members = member_options(entry)
        valid = {m["value"] for m in members}
        if user_input is not None:
            data = {k: v for k, v in self._data.items() if not k.startswith("_")}
            data["_geocoded"] = self._data.get("_geocoded", "")
            data.update({
                CONF_NOTIFY_ARRIVE: user_input[CONF_NOTIFY_ARRIVE],
                CONF_NOTIFY_LEAVE: user_input[CONF_NOTIFY_LEAVE],
                CONF_INSTANT: user_input.get(CONF_INSTANT, False),
                CONF_WATCH: list(user_input.get(CONF_WATCH) or []),
                CONF_RECIPIENTS: list(user_input.get(CONF_RECIPIENTS) or []),
            })
            current = self._current()
            if current is None:
                return self.async_create_entry(title=self._title, data=data)
            return self.async_update_and_abort(entry, current, title=self._title, data=data)

        schema = vol.Schema({
            vol.Required(CONF_NOTIFY_ARRIVE, default=self._data.get(CONF_NOTIFY_ARRIVE, True)): selector.BooleanSelector(),
            vol.Required(CONF_NOTIFY_LEAVE, default=self._data.get(CONF_NOTIFY_LEAVE, True)): selector.BooleanSelector(),
            vol.Required(CONF_INSTANT, default=self._data.get(
                CONF_INSTANT, self._data.get(CONF_ZONE) == "zone.home")): selector.BooleanSelector(),
            vol.Optional(CONF_WATCH, default=[m for m in self._data.get(CONF_WATCH) or [] if m in valid]):
                _multi_select(members),
            vol.Optional(CONF_RECIPIENTS, default=[m for m in self._data.get(CONF_RECIPIENTS) or [] if m in valid]):
                _multi_select(members),
        })
        return self.async_show_form(step_id="alerts", data_schema=schema,
                                    description_placeholders={"name": self._title})
