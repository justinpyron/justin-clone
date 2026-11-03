"""Tools the voice agent can call."""

from app.tools.weather import get_current_weather

TOOLS = [get_current_weather]
