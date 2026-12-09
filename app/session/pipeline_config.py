"""How the pipeline is built for one session: its PipelineConfig, built from its runner args."""

from dataclasses import dataclass, replace
from typing import Literal

from pipecat.runner.types import RunnerArguments, TelnyxCallData

TELEPHONY_SAMPLE_RATE = 8000


@dataclass(frozen=True)
class STTConfig:
    provider: Literal["deepgram_flux"]
    model: str


@dataclass(frozen=True)
class LLMConfig:
    provider: Literal["anthropic", "openai"]
    model: str


@dataclass(frozen=True)
class TTSConfig:
    provider: Literal["deepgram_flux", "cartesia", "elevenlabs"]
    voice: str
    model: str | None = None  # Cartesia and ElevenLabs need one; leave it None for Deepgram Flux


@dataclass(frozen=True)
class PipelineConfig:
    """Everything that shapes how the pipeline is built. Fixed for the whole session.

    It holds only plain values, like provider names and model IDs; agent.py builds the
    services from them. If a tool needs it instead, it goes in ToolDeps.
    """

    stt: STTConfig
    llm: LLMConfig
    tts: TTSConfig
    # The defaults are Pipecat's own (16 kHz in, 24 kHz out), which suit WebRTC.
    audio_in_rate: int = 16000
    audio_out_rate: int = 24000


DEFAULT_PIPELINE_CONFIG = PipelineConfig(
    stt=STTConfig(provider="deepgram_flux", model="flux-general-en"),
    llm=LLMConfig(provider="anthropic", model="claude-haiku-5-5"),
    # The voice is a Cartesia clone of Justin's voice.
    tts=TTSConfig(
        provider="cartesia",
        voice="9328871f-9a62-404d-85c5-fdc2c51de112",
        model="sonic-3.6",
    ),
)


def build_pipeline_config(runner_args: RunnerArguments) -> PipelineConfig:
    """Build an agent session's PipelineConfig from its runner args."""
    # Imported here: call_profiles imports this file, so importing it at the top would be a
    # cycle.
    from app.session.call_profiles import profile_for, read_call_numbers

    to_number, _ = read_call_numbers(runner_args)
    config = profile_for(to_number).pipeline_config
    if isinstance(runner_args.call_data, TelnyxCallData):
        config = replace(
            config,
            audio_in_rate=TELEPHONY_SAMPLE_RATE,
            audio_out_rate=TELEPHONY_SAMPLE_RATE,
        )
    return config
