"""Current weather lookup via OpenWeatherMap."""

import os
from datetime import UTC, datetime

import httpx
from pipecat.services.llm_service import FunctionCallParams

OPENWEATHERMAP_URL = "https://api.openweathermap.org"


def to_local_time(unix_time: int, utc_offset_seconds: int) -> str:
    local_time = datetime.fromtimestamp(unix_time + utc_offset_seconds, UTC)
    return local_time.strftime("%I:%M %p")


async def get_current_weather(params: FunctionCallParams, city: str):
    """Get the current weather for a city.

    Args:
        city: City name, with the full state or country name if needed,
            e.g. "Springfield, Illinois". Don't abbreviate the state.
    """
    api_key = os.environ["OPENWEATHERMAP_API_KEY"]
    async with httpx.AsyncClient(base_url=OPENWEATHERMAP_URL, timeout=5) as client:
        geocode = await client.get(
            "/geo/1.0/direct",
            params={"q": city, "limit": 1, "appid": api_key},
        )
        locations = geocode.raise_for_status().json()
        if not locations:
            await params.result_callback({"error": f"Could not find {city}"})
            return

        location = locations[0]
        weather = await client.get(
            "/data/2.5/weather",
            params={
                "lat": location["lat"],
                "lon": location["lon"],
                "units": "imperial",
                "appid": api_key,
            },
        )
        data = weather.raise_for_status().json()

    await params.result_callback(
        {
            "city": location["name"],
            "conditions": data["weather"][0]["description"],
            "temperature_fahrenheit": round(data["main"]["temp"]),
            "min_temperature_fahrenheit": round(data["main"]["temp_min"]),
            "max_temperature_fahrenheit": round(data["main"]["temp_max"]),
            "sunrise": to_local_time(data["sys"]["sunrise"], data["timezone"]),
            "sunset": to_local_time(data["sys"]["sunset"], data["timezone"]),
        }
    )
