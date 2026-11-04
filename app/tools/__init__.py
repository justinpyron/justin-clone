"""Tools the voice agent can call."""

from app.tools.movies import get_movie_details
from app.tools.weather import get_current_weather

TOOLS = [get_current_weather, get_movie_details]
