"""What the agent is told and what it can do, built from its mode."""

from dataclasses import dataclass
from textwrap import dedent
from typing import get_args

from pipecat.frames.frames import (
    FunctionCallResultProperties,
    LLMRunFrame,
    LLMUpdateSettingsFrame,
)
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.settings import LLMSettings

from app.prompts import PROMPT_BASE, PROMPT_MOVIES, PROMPT_WEATHER
from app.session.tool_deps import Mode, ToolDeps
from app.tools import TOOLS_MOVIES, TOOLS_WEATHER

MODE_PROMPTS: dict[Mode, str] = {"movies": PROMPT_MOVIES, "weather": PROMPT_WEATHER}
MODE_TOOLS: dict[Mode, list] = {"movies": TOOLS_MOVIES, "weather": TOOLS_WEATHER}


@dataclass(frozen=True)
class ModeConfig:
    """What the LLM gets in one mode: its system prompt and tools."""

    system_instruction: str
    tools: list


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


def build_mode_config(mode: Mode) -> ModeConfig:
    """Build the system prompt and tools for `mode`. Pure: reads nothing else."""
    return ModeConfig(
        system_instruction=build_system_instruction(mode),
        tools=[*MODE_TOOLS[mode], switch_mode],
    )


# Why switch_mode is defined here and not in app/tools/:
# switch_mode calls build_mode_config, and build_mode_config puts switch_mode in every mode's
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
    deps: ToolDeps = params.app_resources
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

    mode_config = build_mode_config(mode)  # build first: a failure changes nothing
    deps.mode = mode

    async def apply():
        params.context.set_tools(mode_config.tools)
        await params.pipeline_worker.queue_frames(
            [
                LLMUpdateSettingsFrame(
                    delta=LLMSettings(system_instruction=mode_config.system_instruction)
                ),
                LLMRunFrame(),
            ]
        )

    await params.result_callback(
        result={"mode": mode},
        properties=FunctionCallResultProperties(run_llm=False, on_context_updated=apply),
    )
