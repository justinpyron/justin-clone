"""What the tools get for one session: its ToolDeps, built from the session's runner args."""

import os
from dataclasses import dataclass
from typing import Literal

import httpx
from pipecat.runner.types import RunnerArguments

# Mode lives here, not in mode_config.py: that file imports this one, so importing
# Mode from there would be a cycle.
Mode = Literal["movies", "weather"]

# httpx's default limits, except that idle connections stay open for 5 minutes, not 5 seconds.
# Tool calls are often more than 5 seconds apart, so the default would rarely reuse one.
HTTP_LIMITS = httpx.Limits(
    max_connections=100,
    max_keepalive_connections=20,
    keepalive_expiry=300,
)


@dataclass
class ToolDeps:
    """Everything the tools get for one session, as `params.app_resources`.

    If a tool needs it, it goes here. That covers three kinds of things:
    - State that changes during the session, like `mode`
    - Facts about the session, like the phone numbers
    - Clients the tools share, like HTTP clients

    If the pipeline needs it, like the audio sample rates, it goes in PipelineConfig instead.
    """

    # === State ===
    mode: Mode  # the active mode: the session starts in it, and only switch_mode changes it

    # === Facts ===
    to_number: str | None
    from_number: str | None

    # === Clients ===
    client_tmdb: httpx.AsyncClient
    client_openweathermap: httpx.AsyncClient

    async def aclose(self) -> None:
        """Close the clients. bot() calls this when the session ends."""
        await self.client_tmdb.aclose()
        await self.client_openweathermap.aclose()


def build_tool_deps(runner_args: RunnerArguments) -> ToolDeps:
    """Build an agent session's ToolDeps from its runner args."""
    # Imported here: call_profiles imports this file (for Mode), so importing it at the top
    # would be a cycle.
    from app.session.call_profiles import profile_for, read_call_numbers

    to_number, from_number = read_call_numbers(runner_args)
    return ToolDeps(
        mode=profile_for(to_number).mode,
        to_number=to_number,
        from_number=from_number,
        client_tmdb=create_client_tmdb(),
        client_openweathermap=create_client_openweathermap(),
    )


def create_client_tmdb() -> httpx.AsyncClient:
    """A TMDB client that sends the API token with every request."""
    return httpx.AsyncClient(
        base_url="https://api.themoviedb.org/3",
        headers={"Authorization": f"Bearer {os.environ['TMDB_API_TOKEN']}"},
        timeout=5,
        limits=HTTP_LIMITS,
    )


def create_client_openweathermap() -> httpx.AsyncClient:
    """An OpenWeatherMap client that sends the API key with every request."""
    return httpx.AsyncClient(
        base_url="https://api.openweathermap.org",
        params={"appid": os.environ["OPENWEATHERMAP_API_KEY"]},
        timeout=5,
        limits=HTTP_LIMITS,
    )
