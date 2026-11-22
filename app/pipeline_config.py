"""How the pipeline is built for one session: its PipelineConfig, built from its runner args."""

from dataclasses import dataclass

from pipecat.runner.types import RunnerArguments, TelnyxCallData

TELEPHONY_SAMPLE_RATE = 8000


@dataclass(frozen=True)
class PipelineConfig:
    """Everything that shapes how the pipeline is built. Fixed for the whole session.

    If a tool needs it instead, it goes in ToolDeps.
    """

    # The defaults are Pipecat's own (16 kHz in, 24 kHz out), which suit WebRTC.
    audio_in_rate: int = 16000
    audio_out_rate: int = 24000


def build_pipeline_config(runner_args: RunnerArguments) -> PipelineConfig:
    """Build an agent session's PipelineConfig from its runner args."""
    if isinstance(runner_args.call_data, TelnyxCallData):
        return PipelineConfig(
            audio_in_rate=TELEPHONY_SAMPLE_RATE,
            audio_out_rate=TELEPHONY_SAMPLE_RATE,
        )
    return PipelineConfig()
