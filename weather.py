from datetime import date

import requests

from feed_sources import HEADERS

LOCATION_NAME = "Highland, California"
LOCATION_LATITUDE = 34.1283
LOCATION_LONGITUDE = -117.2087
WEATHER_LABELS = {
    0: "Clear",
    1: "Mostly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Freezing fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Heavy drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    80: "Rain showers",
    81: "Rain showers",
    82: "Heavy rain showers",
    95: "Thunderstorms",
    96: "Thunderstorms with hail",
    99: "Thunderstorms with hail",
}


def fetch_daily_forecast(target_date: str) -> dict | None:
    date.fromisoformat(target_date)
    try:
        response = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": LOCATION_LATITUDE,
                "longitude": LOCATION_LONGITUDE,
                "daily": (
                    "weather_code,temperature_2m_max,temperature_2m_min,"
                    "precipitation_probability_max"
                ),
                "temperature_unit": "fahrenheit",
                "timezone": "America/Los_Angeles",
                "start_date": target_date,
                "end_date": target_date,
            },
            headers=HEADERS,
            timeout=10,
        )
        response.raise_for_status()
        daily = response.json().get("daily", {})
        if not daily.get("time"):
            return None

        return {
            "date": daily["time"][0],
            "condition": WEATHER_LABELS.get(
                daily.get("weather_code", [None])[0], "Forecast available"
            ),
            "high_f": daily.get("temperature_2m_max", [None])[0],
            "low_f": daily.get("temperature_2m_min", [None])[0],
            "precipitation_probability": daily.get(
                "precipitation_probability_max", [None]
            )[0],
            "location": LOCATION_NAME,
        }
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
        print(f"    [!] Weather forecast unavailable ({target_date}): {exc}")
        return None
