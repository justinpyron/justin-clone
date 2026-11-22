"""Who an agent session is: its Deps, built from the session's runner args."""

from dataclasses import dataclass
from typing import Literal, get_args

from pipecat.runner.types import RunnerArguments

Mode = Literal["movies", "weather"]


@dataclass
class Deps:
    """Per-session state for the tools, which receive it as `params.app_resources`.

    If a tool needs it, it goes here. If the pipeline needs it, like the audio sample rates,
    it's an argument to `create_worker` instead.
    """

    mode: Mode  # the active mode: the session starts in it, and only switch_mode changes it
    to_number: str | None
    from_number: str | None


def build_deps(runner_args: RunnerArguments) -> Deps:
    """Build an agent session's Deps from its runner args."""
    call = runner_args.call_data
    to_number = call.to_number if call else None
    from_number = call.from_number if call else None
    return Deps(
        mode=pick_mode(to_number, runner_args.body),
        to_number=to_number,
        from_number=from_number,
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
