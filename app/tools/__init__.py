"""Tools the voice agent can call."""

from app.tools.movies import (
    discover_movies,
    get_filmography,
    get_movie_details,
    get_recommendations,
    get_watch_options,
)
from app.tools.weather import get_current_weather

TOOLS = [
    get_current_weather,
    get_movie_details,
    get_recommendations,
    get_watch_options,
    discover_movies,
    get_filmography,
]
