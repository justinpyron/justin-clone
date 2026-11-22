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
from pipecat.services.cartesia.tts import CartesiaTTSService  # noqa: F401  (kept to switch back)
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.services.deepgram.flux.tts import DeepgramFluxTTSService
from pipecat.transports.base_transport import BaseTransport
from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from app.agent_config import build_agent_config
from app.deps import Deps

# The first thing the caller hears. The LLM says it word for word when the call connects.
GREETING = "Hey, I'm Justin's AI clone. How's it going?"
LLM_MODEL = "claude-haiku-5-5"
# Deepgram Flux TTS model. Pipecat calls it the "voice"; Deepgram passes it as the model.
TTS_VOICE_ID = "flux-cole-en"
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


def create_worker(
    transport: BaseTransport,
    deps: Deps,
    audio_in_rate: int,
    audio_out_rate: int,
) -> PipelineWorker:
    """Build the voice agent's worker for any transport. `run_agent` runs it."""
    agent_config = build_agent_config(deps.mode)

    stt = DeepgramFluxSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])
    llm = AnthropicLLMService(
        api_key=os.environ["ANTHROPIC_API_KEY"],
        settings=AnthropicLLMService.Settings(
            model=LLM_MODEL,
            system_instruction=agent_config.system_instruction,
        ),
    )
    tts = DeepgramFluxTTSService(
        api_key=os.environ["DEEPGRAM_API_KEY"],
        settings=DeepgramFluxTTSService.Settings(voice=TTS_VOICE_ID),
    )

    # Flux detects turns itself, so use its turn events directly. Otherwise Pipecat loads a
    # local smart-turn model (ONNX) on every call. That is heavy, blocks the event loop and
    # adds latency, and Flux then overrides it, so the model is never used.
    context = LLMContext(tools=agent_config.tools)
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
            audio_in_sample_rate=audio_in_rate,
            audio_out_sample_rate=audio_out_rate,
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


async def run_agent(
    transport: BaseTransport,
    deps: Deps,
    audio_in_rate: int = 16000,
    audio_out_rate: int = 24000,
    handle_sigint: bool = False,
) -> None:
    """Run the agent for one session on `transport` until it ends.

    `bot()` supplies the transport and the session's Deps. The audio rates default to
    Pipecat's own (16 kHz in, 24 kHz out), which suit WebRTC. Leave `handle_sigint` off
    when the server (uvicorn, the dev runner) owns SIGINT.
    """
    worker = create_worker(transport, deps, audio_in_rate, audio_out_rate)
    runner = WorkerRunner(handle_sigint=handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await runner.cancel()

    async with limit_call_duration(worker):
        await runner.run()
