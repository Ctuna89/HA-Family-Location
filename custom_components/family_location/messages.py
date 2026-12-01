"""Notification texts (Spanish and English)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .const import (
    EV_ARRIVE,
    EV_CHECK_IN,
    EV_LEAVE,
    EV_LOW_BATTERY,
    EV_SOS,
    EV_SPEEDING,
    EV_TRIP_END,
    EV_TRIP_START,
    CONF_UNITS,
    KM_PER_MILE,
    UNITS_AUTO,
    UNITS_IMPERIAL,
)

TEXTS: dict[str, dict[str, tuple[str, str]]] = {
    "es": {
        EV_ARRIVE: ("📍 {name} llegó a {place}", "{name} llegó a {place} a las {time}."),
        EV_LEAVE: ("🚶 {name} salió de {place}", "{name} salió de {place} a las {time}."),
        EV_TRIP_START: ("🚗 {name} va en camino", "{name} salió{from_txt} a las {time}."),
        EV_TRIP_END: ("🏁 {name} terminó un viaje", "{distance} {distance_unit} en {duration}{route} · máx. {max_speed} {speed_unit}."),
        EV_SPEEDING: ("⚠️ Exceso de velocidad: {name}", "{name} va a {speed} {speed_unit}{road_txt} (límite {limit} {speed_unit})."),
        EV_LOW_BATTERY: ("🔋 Batería baja: {name}", "El teléfono de {name} tiene {battery} % de batería."),
        EV_CHECK_IN: ("✅ {name} hizo check-in", "{name} está {where}.{note}"),
        EV_SOS: ("🆘 {name} pide ayuda", "{name} pidió ayuda {where} a las {time}.{note}"),
    },
    "en": {
        EV_ARRIVE: ("📍 {name} arrived at {place}", "{name} arrived at {place} at {time}."),
        EV_LEAVE: ("🚶 {name} left {place}", "{name} left {place} at {time}."),
        EV_TRIP_START: ("🚗 {name} is on the way", "{name} left{from_txt} at {time}."),
        EV_TRIP_END: ("🏁 {name} finished a trip", "{distance} {distance_unit} in {duration}{route} · top {max_speed} {speed_unit}."),
        EV_SPEEDING: ("⚠️ Speeding: {name}", "{name} is going {speed} {speed_unit}{road_txt} (limit {limit} {speed_unit})."),
        EV_LOW_BATTERY: ("🔋 Low battery: {name}", "{name}'s phone is at {battery}% battery."),
        EV_CHECK_IN: ("✅ {name} checked in", "{name} is {where}.{note}"),
        EV_SOS: ("🆘 {name} needs help", "{name} asked for help {where} at {time}.{note}"),
    },
}

WORDS = {
    "es": {"at": "en {}", "near": "cerca de {}", "unknown": "en una ubicación desconocida", "from": " de {}",
           "route_both": " · de {} a {}", "route_from": " · desde {}", "route_to": " · hasta {}",
           "road_highway": " en autopista", "road_street": " en calle"},
    "en": {"at": "at {}", "near": "near {}", "unknown": "at an unknown location", "from": " {}",
           "route_both": " · from {} to {}", "route_from": " · from {}", "route_to": " · to {}",
           "road_highway": " on a highway", "road_street": " on a street"},
}


def lang_of(language: str | None) -> str:
    """Spanish for Spanish installs; English for everything else."""
    return "es" if language and language.lower().startswith("es") else "en"


def _duration(minutes: float) -> str:
    minutes = round(minutes)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60:02d} min"


def _num(value: float, lang: str) -> str:
    text = f"{value:.1f}"
    return text.replace(".", ",") if lang == "es" else text


def uses_imperial(hass: Any, options: dict[str, Any]) -> bool:
    """Miles and mph? The «units» option, or with «auto» (the default) Home Assistant's unit system."""
    units = options.get(CONF_UNITS, UNITS_AUTO)
    if units != UNITS_AUTO:
        return units == UNITS_IMPERIAL
    return getattr(getattr(hass.config, "units", None), "length_unit", None) == "mi"


def _speed(value: Any, imperial: bool) -> Any:
    """A speed in km/h as shown in a text: whole km/h, or whole mph. Empty values stay as they are."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return value if value is not None else ""
    return round(value / KM_PER_MILE) if imperial else round(value)


def where_text(lang: str, place: str | None, address: str | None) -> str:
    w = WORDS[lang]
    if place:
        return w["at"].format(place)
    if address:
        return w["near"].format(address)
    return w["unknown"]


def format_time(when: datetime, lang: str, time_format: str = "24h") -> str:
    """«18:32», or on a 12-hour clock «6:32 PM» (English) / «6:32 p. m.» (Spanish)."""
    if time_format != "12h":
        return when.strftime("%H:%M")
    hour = when.hour % 12 or 12
    if lang == "es":
        suffix = "a. m." if when.hour < 12 else "p. m."
    else:
        suffix = "AM" if when.hour < 12 else "PM"
    return f"{hour}:{when.minute:02d} {suffix}"


# Events whose notification texts can be customized, and the placeholders custom texts can use.
CUSTOMIZABLE = [EV_ARRIVE, EV_LEAVE, EV_TRIP_START, EV_TRIP_END, EV_SPEEDING, EV_LOW_BATTERY, EV_CHECK_IN, EV_SOS]
PLACEHOLDERS = ["name", "place", "time", "from", "to", "from_txt", "route", "distance", "duration", "max_speed",
                "speed", "limit", "road_txt", "battery", "where", "note", "distance_unit", "speed_unit"]


def valid_template(text: str) -> bool:
    """Whether a custom text only uses known placeholders (and well-formed braces)."""
    try:
        text.format(**{key: "x" for key in PLACEHOLDERS})
    except (KeyError, IndexError, ValueError, AttributeError):
        return False
    return True


def build(event_type: str, lang: str, name: str, when: datetime, place: str | None = None,
          data: dict[str, Any] | None = None, where: str = "", note: str = "",
          time_format: str = "24h", custom: dict[str, str] | None = None,
          imperial: bool = False) -> tuple[str, str]:
    """Title and message of a notification. ``custom`` may hold a «title» and/or «message» template that
    replaces the default one. ``imperial`` shows distances in miles and speeds in mph (the event data is
    always in km and km/h)."""
    data = data or {}
    w = WORDS[lang]
    origin, dest = data.get("from"), data.get("to")
    if origin and dest:
        route = w["route_both"].format(origin, dest)
    elif origin:
        route = w["route_from"].format(origin)
    elif dest:
        route = w["route_to"].format(dest)
    else:
        route = ""
    values = {
        "name": name,
        "place": place or "",
        "time": format_time(when, lang, time_format),
        "from_txt": w["from"].format(origin) if origin else "",
        "distance": _num(float(data.get("distance_km") or 0) / (KM_PER_MILE if imperial else 1), lang),
        "distance_unit": "mi" if imperial else "km",
        "speed_unit": "mph" if imperial else "km/h",
        "duration": _duration(float(data.get("duration_min") or 0)),
        "route": route,
        "max_speed": _speed(data.get("max_speed_kmh", 0), imperial),
        "speed": _speed(data.get("speed_kmh", ""), imperial),
        "road_txt": w.get("road_" + str(data.get("road")), ""),
        "limit": _speed(data.get("limit_kmh", ""), imperial),
        "battery": data.get("battery", ""),
        "where": where,
        "note": f" {note}" if note else "",
        "from": origin or "",
        "to": dest or "",
    }
    title, message = TEXTS[lang][event_type]
    custom = custom or {}
    for key, template in (("title", custom.get("title")), ("message", custom.get("message"))):
        if template and valid_template(template):
            if key == "title":
                title = template
            else:
                message = template
    return title.format(**values), message.format(**values)


def maps_url(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}"
