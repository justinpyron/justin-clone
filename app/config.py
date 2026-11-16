"""What the agent is told and what it can do, built from its mode."""

from dataclasses import dataclass
from typing import Literal

from pipecat.runner.types import RunnerArguments

from app.prompts import PROMPT_BASE, PROMPT_MOVIES, PROMPT_WEATHER
from app.tools import TOOLS_MOVIES, TOOLS_WEATHER

Mode = Literal["movies", "weather"]

MODE_PROMPTS: dict[Mode, str] = {"movies": PROMPT_MOVIES, "weather": PROMPT_WEATHER}
MODE_TOOLS: dict[Mode, list] = {"movies": TOOLS_MOVIES, "weather": TOOLS_WEATHER}


@dataclass
class Deps:
    """What every tool receives, as `params.app_resources`. One per agent session."""

    mode: Mode  # the active mode


def load_deps(runner_args: RunnerArguments) -> Deps:
    """Build an agent session's Deps from its runner body, e.g. `{"mode": "weather"}`."""
    body = runner_args.body or {}
    return Deps(mode=body.get("mode", "movies"))


@dataclass(frozen=True)
class AgentConfig:
    system_instruction: str
    tools: list


def build_system_instruction(mode: Mode) -> str:
    """The shared base prompt, then the mode's own instructions."""
    return f"{PROMPT_BASE}\n\n{MODE_PROMPTS[mode]}"


def build_agent_config(mode: Mode) -> AgentConfig:
    """Build the agent's system prompt and tools for `mode`. Pure: reads nothing else."""
    return AgentConfig(
        system_instruction=build_system_instruction(mode),
        tools=MODE_TOOLS[mode],
    )
