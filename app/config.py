"""What the agent is told and what it can do, built from its mode."""

from dataclasses import dataclass
from textwrap import dedent
from typing import Literal, get_args

from pipecat.frames.frames import (
    FunctionCallResultProperties,
    LLMRunFrame,
    LLMUpdateSettingsFrame,
)
from pipecat.runner.types import RunnerArguments
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.settings import LLMSettings

from app.prompts import PROMPT_BASE, PROMPT_MOVIES, PROMPT_WEATHER
from app.tools import TOOLS_MOVIES, TOOLS_WEATHER

Mode = Literal["movies", "weather"]

MODE_PROMPTS: dict[Mode, str] = {"movies": PROMPT_MOVIES, "weather": PROMPT_WEATHER}
MODE_TOOLS: dict[Mode, list] = {"movies": TOOLS_MOVIES, "weather": TOOLS_WEATHER}


@dataclass
class Deps:
    """What every tool receives, as `params.app_resources`. One per agent session."""

    mode: Mode  # the active mode; only switch_mode changes it


# TODO: rename to build_agent_deps to be parallel with build_agent_config
def load_deps(runner_args: RunnerArguments) -> Deps:
    """Build an agent session's Deps from its runner body, e.g. `{"mode": "weather"}`."""
    body = runner_args.body or {}
    return Deps(mode=body.get("mode", "movies"))
    # TODO: Use actual logic to map runner_args to Deps
    # For example: even phone numbers to Movie; odd to Weather

    # TODO: Clearly articulate the distinction and distinct roles played by Deps and the
    # args passed to create_worker in agent.py. Right now, these concepts seem to overlap
    # and seem fuzzy to me, so make it more clear what the responsibilities and boundaries are
    # Perhaps this?:
    # Deps = collection of resources needed by the agent during a run
    # create_worker args = (1) contains Deps, (2) is envelope within which the agent
    # runs, e.g. sample rates
    # TODO: Maybe run_agent should just accept two args: transport and runner_args? And
    # the logic currently in bot() should instead live in run_agent?


# TODO: Move all dataclasses to the top of the file
@dataclass(frozen=True)
class AgentConfig:
    system_instruction: str
    tools: list


# Rename to build_system_prompt
def build_system_instruction(mode: Mode) -> str:
    """The shared base prompt, then the mode's own instructions, each under a heading."""
    # Dedent the template before filling it in: the prompts are already dedented.
    template = dedent(
        """
        ## GENERAL INSTRUCTIONS
        {base_prompt}

        ## CURRENT MODE
        {mode_prompt}
        """
    ).strip()
    return template.format(
        base_prompt=PROMPT_BASE,
        mode_prompt=MODE_PROMPTS[mode],
    )


def build_agent_config(mode: Mode) -> AgentConfig:
    """Build the agent's system prompt and tools for `mode`. Pure: reads nothing else."""
    return AgentConfig(
        system_instruction=build_system_instruction(mode),
        tools=[*MODE_TOOLS[mode], switch_mode],
    )


# Why switch_mode is defined here and not in app/tools/:
# switch_mode calls build_agent_config, and build_agent_config puts switch_mode in every mode's
# tool list. Each needs the other, so they live in one file. In app/tools/, the imports would
# form a cycle: this file imports app.tools, which would import switch_mode, which imports
# this file.
#
# How a switch works. The new prompt has to reach the LLM before the reply runs, and the two
# travel different paths: the prompt goes down the pipeline as a frame, while a tool result
# reaches the LLM directly. So the switch takes three steps:
#   1. Return the result with run_llm=False. Pipecat stores it in the context and doesn't reply.
#   2. Once it's stored, apply() sets the new tools on the context directly. As a frame, they
#      could be dropped if the caller interrupts.
#   3. apply() then queues the new prompt and an LLMRunFrame together. Frames queued together
#      arrive in order, so the reply runs with the new prompt.
# The message history is never touched; the switch leaves only this tool call and its result.
# Keep the docstring for the model: Pipecat sends it as the tool's description.
async def switch_mode(params: FunctionCallParams, mode: str):
    """Switch the call to another mode. Call it on its own, never alongside other tools.

    Args:
        mode: The mode to switch to: "movies" or "weather".
    """
    deps: Deps = params.app_resources
    if mode not in get_args(Mode):
        valid = ", ".join(get_args(Mode))
        await params.result_callback(
            result={"error": f'"{mode}" is not a valid mode. Valid modes: {valid}.'}
        )
        return
    if mode == deps.mode:
        await params.result_callback(
            result={"error": f"The call is already in {mode} mode, so there's nothing to switch."}
        )
        return

    config = build_agent_config(mode)  # build first: a failure changes nothing
    deps.mode = mode

    async def apply():
        params.context.set_tools(config.tools)
        await params.pipeline_worker.queue_frames(
            [
                LLMUpdateSettingsFrame(
                    delta=LLMSettings(system_instruction=config.system_instruction)
                ),
                LLMRunFrame(),
            ]
        )

    await params.result_callback(
        result={"mode": mode},
        properties=FunctionCallResultProperties(run_llm=False, on_context_updated=apply),
    )
