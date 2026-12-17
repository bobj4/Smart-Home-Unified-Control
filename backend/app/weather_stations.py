"""What weather stations send, read into readings (no database here).

- Ecowitt and Ambient Weather consoles and gateways send their readings to
  a "Customized" server every 16 seconds or more: Ecowitt as a form (POST),
  Ambient Weather in the address (GET). Both use the same names (tempf,
  humidity, windspeedmph...), in US units, with the station's PASSKEY (its
  MAC address, hashed). Some send the Weather Underground way instead (ID
  and PASSWORD): the same names.
- A WeatherFlow Tempest hub broadcasts JSON on UDP port 50222: "obs_st"
  every minute (a list of numbers, metric); rain and lightning strikes
  per minute, added up here into the day's.

parse_push and parse_tempest turn these into parts: one per card (the
outdoor readings, indoor, each extra channel's sensor, soil, leak, air
quality), each a list of (name, kind, value) in metric units; leak sensors
also say leak True/False. format_part shows a part in the home's units.
"""

import math
from dataclasses import dataclass, field
from typing import Any

ECOWITT = "ecowitt"
AMBIENT = "ambient_weather"
TEMPEST = "tempest"
INTEGRATIONS = (ECOWITT, AMBIENT, TEMPEST)
BRANDS = {
    ECOWITT: "Ecowitt",
    AMBIENT: "Ambient Weather",
    TEMPEST: "WeatherFlow Tempest",
}
UNITS = ("imperial", "metric")
MAX_FIELDS = 300  # a console sends about 100 at most
COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
PRECIPITATION = {0: "None", 1: "Rain", 2: "Hail", 3: "Rain and hail"}


@dataclass
class Part:
    name: str
    readings: list[tuple[str, str, float]] = field(default_factory=list)
    leak: bool | None = None

    def add(self, name: str, kind: str, value: float | None) -> None:
        if value is not None:
            self.readings.append((name, kind, value))


@dataclass
class Report:
    integration: str
    key: str  # the station: PASSKEY, MAC, Weather Underground ID, or serial
    model: str
    parts: dict[str, Part]
    # Tempest: this minute's rain (mm) and lightning strikes, to add up
    rain_mm: float = 0.0
    strikes: int = 0


# ------------------------------------------------------------ units


def f_to_c(value: float) -> float:
    return (value - 32) * 5 / 9


def mph_to_ms(value: float) -> float:
    return value * 0.44704


def in_to_mm(value: float) -> float:
    return value * 25.4


def inhg_to_hpa(value: float) -> float:
    return value * 33.8639


def dew_point(temp_c: float, humidity: float) -> float | None:
    """Magnus formula; None for a humidity of 0."""
    if humidity <= 0:
        return None
    gamma = math.log(humidity / 100) + 17.62 * temp_c / (243.12 + temp_c)
    return 243.12 * gamma / (17.62 - gamma)


def _number(fields: dict[str, str], name: str) -> float | None:
    text = fields.get(name)
    if text is None:
        return None
    try:
        value = float(str(text).strip().rstrip("%"))
    except ValueError:
        return None
    if math.isnan(value) or math.isinf(value) or abs(value) > 100_000:
        return None
    return value


def _converted(fields: dict[str, str], name: str, convert: Any) -> float | None:
    value = _number(fields, name)
    return None if value is None else convert(value)


# ------------------------------------------------------------ Ecowitt / Ambient


def brand_of(fields: dict[str, str]) -> str:
    """Ambient Weather consoles say "AMBWeather..."; the rest are Ecowitt
    (and the brands that sell Ecowitt's: Froggit, Misol, Sainlogic...)."""
    kind = (fields.get("stationtype") or fields.get("softwaretype") or "").upper()
    return AMBIENT if kind.startswith("AMB") else ECOWITT


def push_key(fields: dict[str, str]) -> str | None:
    for name in ("PASSKEY", "MAC", "ID"):
        value = (fields.get(name) or "").strip()
        if value and len(value) <= 64 and value.isprintable():
            return value.replace(":", "").upper() if name == "MAC" else value
    return None


def _outdoor(fields: dict[str, str]) -> Part:
    part = Part("Outdoor")
    temp = _converted(fields, "tempf", f_to_c)
    humidity = _number(fields, "humidity")
    part.add("temperature", "temp", temp)
    part.add("humidity", "percent", humidity)
    if temp is not None and humidity is not None:
        part.add("dew_point", "temp", dew_point(temp, humidity))
    speed = _converted(fields, "windspeedmph", mph_to_ms)
    if speed is not None:
        direction = _number(fields, "winddir")
        part.add("wind", "wind", speed)
        part.add("wind_from", "direction", direction)
    part.add("gust", "speed", _converted(fields, "windgustmph", mph_to_ms))
    part.add("gust_today", "speed", _converted(fields, "maxdailygust", mph_to_ms))
    # A piezo rain gauge (WS90...) when there is no tipping one.
    rate = (
        "rainratein"
        if "rainratein" in fields
        else "rrain_piezo"
        if "rrain_piezo" in fields
        else "hourlyrainin"  # Ambient Weather: the rate, per hour
    )
    part.add("rain_rate", "rain_rate", _converted(fields, rate, in_to_mm))
    daily = "dailyrainin" if "dailyrainin" in fields else "drain_piezo"
    part.add("rain_today", "rain", _converted(fields, daily, in_to_mm))
    pressure = "baromrelin" if "baromrelin" in fields else "baromabsin"
    part.add("pressure", "pressure", _converted(fields, pressure, inhg_to_hpa))
    part.add("uv", "uv", _number(fields, "uv"))
    part.add("solar", "solar", _number(fields, "solarradiation"))
    count = _number(fields, "lightning_num")
    if count is None:
        count = _number(fields, "lightning_day")  # Ambient Weather
    part.add("lightning_today", "count", count)
    if count:  # Ecowitt: the last strike's distance, in km
        part.add("lightning_distance", "km", _number(fields, "lightning"))
    return part


def parse_push(fields: dict[str, str]) -> Report | None:
    """A console's upload; None when it is not one (no station key)."""
    key = push_key(fields)
    if key is None:
        return None
    parts: dict[str, Part] = {}
    outdoor = _outdoor(fields)
    parts["main"] = outdoor
    if "tempinf" in fields or "humidityin" in fields:
        indoor = Part("Indoor")
        temp = _converted(fields, "tempinf", f_to_c)
        humidity = _number(fields, "humidityin")
        indoor.add("temperature", "temp", temp)
        indoor.add("humidity", "percent", humidity)
        parts["indoor"] = indoor
    for n in range(1, 11):  # extra temperature and humidity sensors
        if f"temp{n}f" in fields or f"humidity{n}" in fields:
            part = Part(f"Channel {n}")
            part.add("temperature", "temp", _converted(fields, f"temp{n}f", f_to_c))
            part.add("humidity", "percent", _number(fields, f"humidity{n}"))
            parts[f"ch{n}"] = part
    for n in range(1, 17):  # soil moisture (Ecowitt WH51, Ambient soilhum)
        moisture = f"soilmoisture{n}" if f"soilmoisture{n}" in fields else f"soilhum{n}"
        soil_temp = f"soiltemp{n}f"  # Ambient Weather's soil sensors
        if moisture in fields or soil_temp in fields:
            part = Part(f"Soil {n}")
            part.add("moisture", "percent", _number(fields, moisture))
            part.add("temperature", "temp", _converted(fields, soil_temp, f_to_c))
            parts[f"soil{n}"] = part
    for n in range(1, 9):  # Ecowitt WN34 temperature probes (soil, water...)
        if f"tf_ch{n}" in fields:
            part = Part(f"Probe {n}")
            part.add("temperature", "temp", _converted(fields, f"tf_ch{n}", f_to_c))
            parts[f"probe{n}"] = part
    for n in range(1, 5):  # leak sensors (Ecowitt WH55: leak_ch1, Ambient: leak1)
        name = f"leak_ch{n}" if f"leak_ch{n}" in fields else f"leak{n}"
        value = _number(fields, name)
        if value is not None and value in (0, 1):
            parts[f"leak{n}"] = Part(f"Leak {n}", leak=value == 1)
    for n in range(1, 5):  # PM2.5 (Ecowitt WH41/WH43)
        if f"pm25_ch{n}" in fields:
            part = Part(f"Air quality {n}")
            part.add("pm2_5", "pm", _number(fields, f"pm25_ch{n}"))
            part.add("pm2_5_24h", "pm", _number(fields, f"pm25_avg_24h_ch{n}"))
            parts[f"aq{n}"] = part
    for suffix, label, part_id in (
        ("", "outdoor", "aq_out"),
        ("_in", "indoor", "aq_in"),
    ):
        if f"pm25{suffix}" in fields:  # Ambient Weather PM2.5 monitors
            part = Part(f"Air quality ({label})")
            part.add("pm2_5", "pm", _number(fields, f"pm25{suffix}"))
            part.add("pm2_5_24h", "pm", _number(fields, f"pm25{suffix}_24h"))
            parts[part_id] = part
    co2 = "co2" if "co2" in fields else "co2_in"
    if co2 in fields:  # Ecowitt WH45 (CO2, PM2.5, PM10), Ambient CO2
        part = Part("Air quality (CO2)")
        part.add("co2", "ppm", _number(fields, co2))
        part.add("pm2_5", "pm", _number(fields, "pm25_co2"))
        part.add("pm10", "pm", _number(fields, "pm10_co2"))
        part.add("temperature", "temp", _converted(fields, "tf_co2", f_to_c))
        part.add("humidity", "percent", _number(fields, "humi_co2"))
        parts["co2"] = part
    model = str(fields.get("model") or fields.get("stationtype") or "")[:60]
    return Report(brand_of(fields), key, model, parts)


# ------------------------------------------------------------ Tempest


def parse_tempest(message: Any) -> Report | None:
    """One UDP message from a Tempest hub; None for those not shown
    (rapid_wind every 3 seconds, the hub's status...)."""
    if not isinstance(message, dict):
        return None
    serial = message.get("serial_number")
    if not isinstance(serial, str) or not serial or len(serial) > 40:
        return None
    kind = message.get("type")
    if kind != "obs_st":
        return None
    rows = message.get("obs")
    if not isinstance(rows, list) or not rows or not isinstance(rows[-1], list):
        return None
    obs = rows[-1] + [None] * 18
    part = Part("Outdoor")
    temp, humidity = _float(obs[7]), _float(obs[8])
    part.add("temperature", "temp", temp)
    part.add("humidity", "percent", humidity)
    if temp is not None and humidity is not None:
        part.add("dew_point", "temp", dew_point(temp, humidity))
    if _float(obs[2]) is not None:
        part.add("wind", "wind", _float(obs[2]))
        part.add("wind_from", "direction", _float(obs[4]))
    part.add("gust", "speed", _float(obs[3]))
    part.add("station_pressure", "pressure", _float(obs[6]))
    part.add("uv", "uv", _float(obs[10]))
    part.add("solar", "solar", _float(obs[11]))
    part.add("light", "lux", _float(obs[9]))
    rain = _float(obs[12]) or 0.0
    precipitation = _float(obs[13])
    if precipitation is not None and int(precipitation) in PRECIPITATION:
        part.add("precipitation", "precipitation", precipitation)
    strikes = int(_float(obs[15]) or 0)
    if strikes:
        part.add("lightning_distance", "km", _float(obs[14]))
    part.add("battery", "volt", _float(obs[16]))
    model = "Tempest" + (f" (hub {message['hub_sn']})" if message.get("hub_sn") else "")
    return Report(
        TEMPEST,
        serial,
        str(model)[:60],
        {"main": part},
        rain_mm=max(rain, 0.0),
        strikes=max(strikes, 0),
    )


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if math.isnan(value) or math.isinf(value):
        return None
    return float(value)


# ------------------------------------------------------------ showing


def _show(kind: str, value: float, units: str) -> str:
    us = units == "imperial"
    if kind == "temp":
        return f"{value * 9 / 5 + 32:.1f} °F" if us else f"{value:.1f} °C"
    if kind == "percent":
        return f"{value:.0f}%"
    if kind in ("speed", "wind"):
        return f"{value / 0.44704:.1f} mph" if us else f"{value * 3.6:.1f} km/h"
    if kind == "direction":
        return f"{COMPASS[round(value / 45) % 8]} ({value:.0f}°)"
    if kind == "rain":
        return f"{value / 25.4:.2f} in" if us else f"{value:.1f} mm"
    if kind == "rain_rate":
        return f"{value / 25.4:.2f} in/h" if us else f"{value:.1f} mm/h"
    if kind == "pressure":
        return f"{value / 33.8639:.2f} inHg" if us else f"{value:.1f} hPa"
    if kind == "km":
        return f"{value / 1.609344:.0f} mi" if us else f"{value:.0f} km"
    if kind == "solar":
        return f"{value:.0f} W/m²"
    if kind == "lux":
        return f"{value:.0f} lx"
    if kind == "pm":
        return f"{value:.0f} µg/m³"
    if kind == "ppm":
        return f"{value:.0f} ppm"
    if kind == "volt":
        return f"{value:.2f} V"
    if kind == "precipitation":
        return PRECIPITATION.get(int(value), "?")
    return f"{value:g}"  # uv, count


def format_part(part: Part, units: str) -> dict[str, str]:
    """A card's state: its readings as text, in the home's units; a leak
    sensor as an input (Triggered/Clear) like the Zigbee ones."""
    shown: dict[str, str] = {}
    for name, kind, value in part.readings:
        shown[name] = _show(kind, value, units)
    if part.leak is not None:
        shown["input"] = "Triggered" if part.leak else "Clear"
        shown["label"] = "Leak" if part.leak else "Dry"
    return shown
