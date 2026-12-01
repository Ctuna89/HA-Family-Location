from datetime import datetime

from custom_components.family_location import messages


def test_arrive_es():
    title, msg = messages.build("arrive", "es", "James", datetime(2026, 1, 1, 18, 32), "Casa")
    assert title == "📍 James llegó a Casa"
    assert msg == "James llegó a Casa a las 18:32."


def test_trip_end_es():
    data = {"distance_km": 12.37, "duration_min": 83, "from": "Casa", "to": "Trabajo", "max_speed_kmh": 98}
    _, msg = messages.build("trip_end", "es", "Janet", datetime(2026, 1, 1, 9, 0), data=data)
    assert msg == "12,4 km en 1 h 23 min · de Casa a Trabajo · máx. 98 km/h."


def test_speeding_en():
    title, msg = messages.build("speeding", "en", "James", datetime(2026, 1, 1), data={"speed_kmh": 132, "limit_kmh": 120})
    assert "132 km/h" in msg and "120" in msg and title.startswith("⚠️")


def test_language_defaults_to_english():
    assert messages.lang_of("es") == "es"
    assert messages.lang_of("es-419") == "es"
    assert messages.lang_of("en") == "en"
    assert messages.lang_of("de") == "en"
    assert messages.lang_of(None) == "en"


def test_twelve_hour_clock():
    t = datetime(2026, 1, 1, 18, 32)
    assert messages.format_time(t, "en", "12h") == "6:32 PM"
    assert messages.format_time(t, "es", "12h") == "6:32 p. m."
    assert messages.format_time(datetime(2026, 1, 1, 0, 5), "en", "12h") == "12:05 AM"
    assert messages.format_time(datetime(2026, 1, 1, 12, 0), "en", "12h") == "12:00 PM"
    assert messages.format_time(t, "en", "24h") == "18:32"
    _, msg = messages.build("arrive", "en", "James", t, "Home", time_format="12h")
    assert msg == "James arrived at Home at 6:32 PM."


def test_custom_texts():
    t = datetime(2026, 1, 1, 18, 32)
    title, msg = messages.build("arrive", "en", "James", t, "Home",
                                custom={"title": "🏡 {name} is at {place}"})
    assert title == "🏡 James is at Home" and msg == "James arrived at Home at 18:32."
    _, msg = messages.build("trip_end", "en", "James", t, data={"distance_km": 3.2, "from": "Home", "to": "Work"},
                            custom={"message": "{name}: {from} → {to}, {distance} km"})
    assert msg == "James: Home → Work, 3.2 km"
    assert messages.valid_template("{name} at {place}")
    assert not messages.valid_template("{nombre}") and not messages.valid_template("{name") \
        and not messages.valid_template("{0}")
    # an invalid template never breaks a notification: the default text is used
    title, _ = messages.build("arrive", "en", "James", t, "Home", custom={"title": "{oops}"})
    assert title == "📍 James arrived at Home"


def test_imperial_units():
    t = datetime(2026, 1, 1, 9, 0)
    data = {"distance_km": 16.09344, "duration_min": 20, "max_speed_kmh": 104.6}
    _, msg = messages.build("trip_end", "en", "Janet", t, data=data, imperial=True)
    assert msg == "10.0 mi in 20 min · top 65 mph."
    _, msg = messages.build("speeding", "en", "James", t, data={"speed_kmh": 132, "limit_kmh": 120, "road": "highway"},
                            imperial=True)
    assert msg == "James is going 82 mph on a highway (limit 75 mph)."
    _, msg = messages.build("trip_end", "en", "Janet", t, data={"distance_km": 3.2},
                            custom={"message": "{distance} {distance_unit}"})
    assert msg == "3.2 km"


class _Units:
    def __init__(self, length_unit):
        self.length_unit = length_unit


class _Hass:
    def __init__(self, length_unit):
        self.config = type("Config", (), {"units": _Units(length_unit)})()


def test_uses_imperial():
    assert messages.uses_imperial(_Hass("mi"), {}) is True
    assert messages.uses_imperial(_Hass("km"), {}) is False
    assert messages.uses_imperial(_Hass("mi"), {"units": "auto"}) is True
    assert messages.uses_imperial(_Hass("mi"), {"units": "metric"}) is False
    assert messages.uses_imperial(_Hass("km"), {"units": "imperial"}) is True
