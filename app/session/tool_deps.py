"""What the tools get for one session: its ToolDeps, built from the session's runner args."""

import os
from dataclasses import dataclass
from typing import Literal, get_args

import httpx
from pipecat.runner.types import RunnerArguments

# Mode lives here, not in mode_config.py: that file imports this one, so importing
# Mode from there would be a cycle.
Mode = Literal["movies", "weather"]

# httpx's default limits, except that idle connections stay open for 60 seconds, not 5.
# Tool calls are often more than 5 seconds apart, so the default would rarely reuse one.
HTTP_LIMITS = httpx.Limits(
    max_connections=100,
    max_keepalive_connections=20,
    keepalive_expiry=60,
)


@dataclass
class ToolDeps:
    """Everything the tools get for one session, as `params.app_resources`.

    If a tool needs it, it goes here. That covers three kinds of things:
    - State that changes during the session, like `mode`
    - Facts about the session, like the phone numbers
    - Clients the tools share, like a database connection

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
    call = runner_args.call_data
    to_number = call.to_number if call else None
    from_number = call.from_number if call else None
    return ToolDeps(
        mode=pick_mode(to_number, runner_args.body),
        to_number=to_number,
        from_number=from_number,
        client_tmdb=create_client_tmdb(),
        client_openweathermap=create_client_openweathermap(),
    )


def pick_mode(to_number: str | None, runner_args_body: dict | None) -> Mode:
    """The starting mode: from the dialed number if there is one, else from the runner body.

    The runner body sets it as e.g. `{"mode": "weather"}`.
    """
    if to_number:
        # Placeholder rule: numbers ending in an even digit get movies, odd ones weather.
        return "movies" if int(to_number[-1]) % 2 == 0 else "weather"
    mode = (runner_args_body or {}).get("mode", "movies")
    if mode not in get_args(Mode):
        valid = ", ".join(get_args(Mode))
        raise ValueError(f'"{mode}" is not a valid mode. Valid modes: {valid}.')
    return mode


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
