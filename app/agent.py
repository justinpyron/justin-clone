"""The voice agent: STT -> LLM -> TTS, independent of the audio transport."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from braintrust.integrations.pipecat import BraintrustPipecatObserver
from loguru import logger
from pipecat.frames.frames import (
    EndFrame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    LLMRunFrame,
    TTSSpeakFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.anthropic.llm import AnthropicLLMService
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.services.deepgram.flux.tts import DeepgramFluxTTSService
from pipecat.services.elevenlabs.dialogue.tts import ElevenLabsDialogueTTSService
from pipecat.services.llm_service import LLMService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_transport import BaseTransport
from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from app.session.call_record import CallRecord
from app.session.mode_config import build_mode_config
from app.session.pipeline_config import LLMConfig, PipelineConfig, STTConfig, TTSConfig
from app.session.tool_deps import ToolDeps

# The first thing the caller hears. The LLM says it word for word when the call connects.
GREETING = "Hey, I'm Justin's AI clone. How's it going?"
# End the call if nobody speaks for this long.
IDLE_TIMEOUT_SECS = 90
# End the call after this long even if the conversation is active. Set the
# MAX_CALL_SECS env var to override it, e.g. a short value to test the goodbye.
DEFAULT_MAX_CALL_SECS = 600


class SingleToolSpanObserver(BraintrustPipecatObserver):
    """Log each tool call to Braintrust as one span instead of three.

    Pipecat broadcasts tool call frames, sending one copy downstream and one
    upstream. The copies have different IDs, so Braintrust's observer treats them
    as separate events. A single tool call then produces three spans: an
    unfinished one with no output, plus two identical ones with the result.

    This fixes the bug by ignoring the upstream copies, so the observer sees each
    tool call start and finish once. The tool itself was only ever called once.
    All other logging is inherited from BraintrustPipecatObserver unchanged.

    Delete this class once Braintrust's observer handles broadcast frames.
    """

    async def on_push_frame(self, data):
        tool_frames = (FunctionCallInProgressFrame, FunctionCallResultFrame)
        if isinstance(data.frame, tool_frames) and data.direction == FrameDirection.UPSTREAM:
            return
        await super().on_push_frame(data)


def create_stt(config: STTConfig) -> STTService:
    """Build the STT service that `config` names."""
    match config.provider:
        case "deepgram_flux":
            return DeepgramFluxSTTService(
                api_key=os.environ["DEEPGRAM_API_KEY"],
                settings=DeepgramFluxSTTService.Settings(model=config.model),
            )
    raise ValueError(f"Unknown STT provider: {config.provider}")


def create_llm(config: LLMConfig, system_instruction: str) -> LLMService:
    """Build the LLM service that `config` names, starting with `system_instruction`.

    Thinking is always off: on a call, a fast reply matters more than a deeper one.
    """
    match config.provider:
        case "anthropic":
            return AnthropicLLMService(
                api_key=os.environ["ANTHROPIC_API_KEY"],
                settings=AnthropicLLMService.Settings(
                    model=config.model,
                    system_instruction=system_instruction,
                    thinking=AnthropicLLMService.ThinkingConfig(type="disabled"),
                ),
            )
        case "openai":
            return OpenAILLMService(
                api_key=os.environ["OPENAI_API_KEY"],
                settings=OpenAILLMService.Settings(
                    model=config.model,
                    system_instruction=system_instruction,
                    extra={"reasoning_effort": "none"},
                ),
            )
    raise ValueError(f"Unknown LLM provider: {config.provider}")


def create_tts(config: TTSConfig) -> TTSService:
    """Build the TTS service that `config` names."""
    match config.provider:
        case "deepgram_flux":
            # Flux takes only a voice: Pipecat calls Deepgram's model the "voice".
            return DeepgramFluxTTSService(
                api_key=os.environ["DEEPGRAM_API_KEY"],
                settings=DeepgramFluxTTSService.Settings(voice=config.voice),
            )
        case "cartesia":
            return CartesiaTTSService(
                api_key=os.environ["CARTESIA_API_KEY"],
                settings=CartesiaTTSService.Settings(model=config.model, voice=config.voice),
            )
        case "elevenlabs":
            # The Text-to-Dialogue service: ElevenLabs serves Eleven v3 and v4 models only there.
            return ElevenLabsDialogueTTSService(
                api_key=os.environ["ELEVENLABS_API_KEY"],
                settings=ElevenLabsDialogueTTSService.Settings(
                    model=config.model, voice=config.voice
                ),
            )
    raise ValueError(f"Unknown TTS provider: {config.provider}")


def create_worker(
    transport: BaseTransport,
    deps: ToolDeps,
    pipeline_config: PipelineConfig,
    record: CallRecord,
) -> tuple[PipelineWorker, LLMContext]:
    """Build the voice agent's worker for any transport, and the context it runs on.

    `run_agent` runs the worker. The turn handlers add each spoken turn to `record`.
    """
    mode_config = build_mode_config(deps.mode)

    stt = create_stt(pipeline_config.stt)
    llm = create_llm(pipeline_config.llm, mode_config.system_instruction)
    tts = create_tts(pipeline_config.tts)

    context = LLMContext(tools=mode_config.tools)
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(user_turn_strategies=ExternalUserTurnStrategies()),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=pipeline_config.audio_in_rate,
            audio_out_sample_rate=pipeline_config.audio_out_rate,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        idle_timeout_secs=IDLE_TIMEOUT_SECS,
        observers=[SingleToolSpanObserver()],
        app_resources=deps,
    )

    # ===== Event handlers =====
    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        # The LLM speaks the greeting instead of TTS directly, so it takes the same path as every
        # other turn: evals see it as an LLM response, and it is already in the LLMContext.
        context.add_message(
            {
                "role": "developer",
                "content": f'Open the call by saying exactly this, and nothing more: "{GREETING}"',
            }
        )
        await worker.queue_frames([LLMRunFrame()])

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message):
        logger.info(f"User: {message.content}")
        record.add_user_turn(message)

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message):
        if message.content:
            suffix = " [interrupted]" if message.interrupted else ""
            logger.info(f"Bot: {message.content}{suffix}")
        record.add_bot_turn(message)

    return worker, context


async def end_call_after(worker: PipelineWorker, seconds: float) -> None:
    """Say goodbye and end the call once it has run for `seconds`."""
    await asyncio.sleep(seconds)
    logger.info(f"Call reached {seconds} seconds, ending it")
    await worker.queue_frames([TTSSpeakFrame("I have to go now. Goodbye!"), EndFrame()])


@asynccontextmanager
async def limit_call_duration(worker: PipelineWorker):
    """Wrap `runner.run()` to end the call after MAX_CALL_SECS (default 600)."""
    seconds = int(os.environ.get("MAX_CALL_SECS", DEFAULT_MAX_CALL_SECS))
    timer = asyncio.create_task(end_call_after(worker, seconds))
    try:
        yield
    finally:
        timer.cancel()


async def run_agent(
    transport: BaseTransport,
    deps: ToolDeps,
    pipeline_config: PipelineConfig,
    call_records_dir: Path | None = None,
    handle_sigint: bool = False,
) -> None:
    """Run the agent for one session on `transport` until it ends.

    `bot()` supplies the transport, the session's ToolDeps, and its PipelineConfig. If
    `call_records_dir` is set, the call's transcript and model messages are saved there when
    it ends. Leave `handle_sigint` off when the server (uvicorn, the dev runner) owns SIGINT.
    """
    record = CallRecord()
    worker, context = create_worker(
        transport=transport,
        deps=deps,
        pipeline_config=pipeline_config,
        record=record,
    )
    runner = WorkerRunner(handle_sigint=handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await runner.cancel()

    try:
        async with limit_call_duration(worker):
            await runner.run()
    finally:
        # Save once run() returns: by then the last turn is in, even if the caller hung up.
        if call_records_dir:
            # The final mode's prompt: switch_mode can change it during the call.
            system_instruction = build_mode_config(deps.mode).system_instruction
            folder = record.save(call_records_dir, context, system_instruction)
            logger.info(f"Saved call record to {folder}")
