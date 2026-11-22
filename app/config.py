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
    """Per-session state for the tools, which receive it as `params.app_resources`.

    If a tool needs it, it goes here. If the pipeline needs it, like the audio sample rates,
    it's an argument to `create_worker` instead.
    """

    mode: Mode  # the active mode: the session starts in it, and only switch_mode changes it
    to_number: str | None  # the number the caller dialed; None outside phone calls
    from_number: str | None  # the caller's number; None outside phone calls


@dataclass(frozen=True)
class AgentConfig:
    system_instruction: str
    tools: list


def load_deps(runner_args: RunnerArguments) -> Deps:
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
