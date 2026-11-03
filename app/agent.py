"""The voice agent: STT -> LLM -> TTS, independent of the audio transport."""

import asyncio
import os
from contextlib import asynccontextmanager

from braintrust.integrations.pipecat import BraintrustPipecatObserver
from loguru import logger
from pipecat.frames.frames import (
    EndFrame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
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
from pipecat.services.cartesia.turns.stt import CartesiaTurnsSTTService
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.services.deepgram.flux.tts import DeepgramFluxTTSService
from pipecat.services.openai.responses.llm import OpenAIResponsesLLMService
from pipecat.transports.base_transport import BaseTransport
from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies

from app.tools import TOOLS

SYSTEM_PROMPT = (
    "You are a helpful voice assistant. Keep replies brief. "
    "Your replies are spoken aloud, so never use formatting."
)
STT_PROVIDER = "deepgram"  # "deepgram" or "cartesia"
LLM_PROVIDER = "openai"  # "openai" or "anthropic"
TTS_PROVIDER = "deepgram"  # "deepgram" or "cartesia"
# End the call if nobody speaks for this long.
IDLE_TIMEOUT_SECS = 90
# End the call after this long even if the conversation is active. Set the
# MAX_CALL_SECONDS env var to override it, e.g. a short value to test the goodbye.
DEFAULT_MAX_CALL_SECONDS = 600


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


def create_stt():
    # Both services detect turns themselves, so neither needs a VAD.
    if STT_PROVIDER == "deepgram":
        return DeepgramFluxSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])
    if STT_PROVIDER == "cartesia":
        return CartesiaTurnsSTTService(api_key=os.environ["CARTESIA_API_KEY"])
    raise ValueError(f"Unknown STT provider: {STT_PROVIDER}")


def create_llm():
    if LLM_PROVIDER == "openai":
        return OpenAIResponsesLLMService(
            api_key=os.environ["OPENAI_API_KEY"],
            settings=OpenAIResponsesLLMService.Settings(
                model="gpt-6-luna",
                system_instruction=SYSTEM_PROMPT,
            ),
        )
    if LLM_PROVIDER == "anthropic":
        return AnthropicLLMService(
            api_key=os.environ["ANTHROPIC_API_KEY"],
            settings=AnthropicLLMService.Settings(
                model="claude-haiku-5-5",
                system_instruction=SYSTEM_PROMPT,
            ),
        )
    raise ValueError(f"Unknown LLM provider: {LLM_PROVIDER}")


def create_tts():
    if TTS_PROVIDER == "deepgram":
        return DeepgramFluxTTSService(
            api_key=os.environ["DEEPGRAM_API_KEY"],
            settings=DeepgramFluxTTSService.Settings(voice="flux-cole-en"),
        )
    if TTS_PROVIDER == "cartesia":
        return CartesiaTTSService(
            api_key=os.environ["CARTESIA_API_KEY"],
            # Justin clone
            settings=CartesiaTTSService.Settings(voice="baf9e480-9575-4197-be87-3b08dec59aa4"),
            # Clive voice
            # settings=CartesiaTTSService.Settings(voice="b24f41fd-00a3-4cd8-992a-a0c9f13f3ef1"),
        )
    raise ValueError(f"Unknown TTS provider: {TTS_PROVIDER}")


def create_worker(
    transport: BaseTransport, audio_in_rate: int, audio_out_rate: int
) -> PipelineWorker:
    """Build the voice agent's worker for any transport. The caller runs it."""
    stt = create_stt()
    llm = create_llm()
    tts = create_tts()

    # Flux detects turns itself, so use its turn events directly. Otherwise Pipecat loads a
    # local smart-turn model (ONNX) on every call. That is heavy, blocks the event loop and
    # adds latency, and Flux then overrides it, so the model is never used.
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        LLMContext(tools=TOOLS),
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
            audio_in_sample_rate=audio_in_rate,
            audio_out_sample_rate=audio_out_rate,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        idle_timeout_secs=IDLE_TIMEOUT_SECS,
        observers=[SingleToolSpanObserver()],
    )

    # ===== Event handlers =====
    @worker.event_handler("on_pipeline_started")
    async def on_pipeline_started(worker, frame):
        await worker.queue_frames([TTSSpeakFrame("Hey, how's it going?")])
        # TODO: I don't think this gets logged in the Braintrust transcript
        # (but I do think it gets added to the LLMContext)

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message):
        logger.info(f"User: {message.content}")

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message):
        if message.content:
            suffix = " [interrupted]" if message.interrupted else ""
            logger.info(f"Bot: {message.content}{suffix}")

    return worker


async def end_call_after(worker: PipelineWorker, seconds: float) -> None:
    """Say goodbye and end the call once it has run for `seconds`."""
    await asyncio.sleep(seconds)
    logger.info(f"Call reached {seconds} seconds, ending it")
    await worker.queue_frames([TTSSpeakFrame("I have to go now. Goodbye!"), EndFrame()])


@asynccontextmanager
async def limit_call_duration(worker: PipelineWorker):
    """Wrap `runner.run()` to end the call after MAX_CALL_SECONDS (default 600)."""
    seconds = int(os.environ.get("MAX_CALL_SECONDS", DEFAULT_MAX_CALL_SECONDS))
    timer = asyncio.create_task(end_call_after(worker, seconds))
    try:
        yield
    finally:
        timer.cancel()
