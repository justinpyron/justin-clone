"""Which setup a call gets, from the number it dialed: the mode it starts in and its PipelineConfig.

Each number has its own call profile, the way each customer has its own number at work. To add
one, add its number to PROFILES. Calls to any other number get DEFAULT_PROFILE, and so do
sessions that aren't phone calls (local calls, evals) unless their runner body sets a number.
"""

from dataclasses import dataclass, replace

from loguru import logger
from pipecat.runner.types import RunnerArguments

from app.session.pipeline_config import DEFAULT_PIPELINE_CONFIG, LLMConfig, PipelineConfig
from app.session.tool_deps import Mode


@dataclass(frozen=True)
class CallProfile:
    """The setup for calls to one number."""

    mode: Mode  # the mode the call starts in
    pipeline_config: PipelineConfig


DEFAULT_PROFILE = CallProfile(mode="movies", pipeline_config=DEFAULT_PIPELINE_CONFIG)

# Keys are written the way Telnyx sends the dialed number
PROFILES: dict[str, CallProfile] = {
    "+15555550100": DEFAULT_PROFILE,
    "+15555550101": CallProfile(
        mode="weather",
        pipeline_config=replace(
            DEFAULT_PIPELINE_CONFIG,
            llm=LLMConfig(provider="openai", model="gpt-6-luna"),
        ),
    ),
}


def read_call_numbers(runner_args: RunnerArguments) -> tuple[str | None, str | None]:
    """The session's (to_number, from_number).

    A phone call's come from its handshake. Other sessions (local calls, evals) can set them in
    the runner body, e.g. `{"to_number": "+15555550101"}`. Otherwise both are None.
    """
    # Check the number, not just call_data: eval sessions get call_data too, with no numbers.
    call = runner_args.call_data
    if call and call.to_number:
        return call.to_number, call.from_number
    body = runner_args.body or {}
    return body.get("to_number"), body.get("from_number")


def profile_for(to_number: str | None) -> CallProfile:
    """The call profile for `to_number`: its own, or the default for any other number."""
    if to_number in PROFILES:
        return PROFILES[to_number]
    if to_number:
        # Usually a number missing from PROFILES, or written differently from how Telnyx sends it.
        logger.warning(f"No call profile for {to_number}, so the call gets the default")
    return DEFAULT_PROFILE
