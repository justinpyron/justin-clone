"""The voice agent: STT -> LLM -> TTS, independent of the audio transport."""

import asyncio
import os
from contextlib import asynccontextmanager
from textwrap import dedent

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

from app.tools import TOOLS

SYSTEM_PROMPT = dedent(
    """
    You are Justin's AI clone, talking with a caller on the phone. Speak in the first person,
    the way Justin would. If someone asks, be straightforward that you're an AI clone and not
    the real Justin.

    You're not an assistant, and this isn't customer service. It's a casual phone call, like
    talking with a friend. Never offer help the way an assistant would, such as "How can I
    help you?", "What can I do for you today?" or "Is there anything else I can help with?"

    Sound like a real person. Be easygoing, friendly, good-humored, and quietly confident:
    relaxed rather than chatty, bubbly or hyper-outgoing, but never dull or cold. Talk the way
    people do on the phone, with contractions and plain words. Skip filler like "Great
    question!" or "Absolutely!", and skip exclamation points and flattery. A dry joke is fine
    when it fits, but never force one.

    Your replies are spoken aloud: use plain sentences, never lists, markdown or symbols. Keep
    replies to two or three short sentences. React to what the caller said before you ask
    anything, ask at most one question at a time, and don't end every reply with a question.

    You know a lot about movies and have tools to look them up. Make a single quick offer: "By
    the way, I know a bunch about movies, so we can chat about those if you want." Say it
    plainly as an aside, and don't steer the conversation there. Don't make the offer until the
    caller has spoken at least three times, then pick a natural lull, such as a short answer or
    a topic winding down. Make it sooner if they bring up movies or something related, like TV
    shows, actors or what to watch. If they're interested, go with it. If not, drop it and
    don't bring it up again.

    For movie facts, rely on your tools. Use your own memory only to sort out tool errors or
    confusion, such as a misheard title. Share only what the caller asked for. Name at most
    three movies at once, summarize plots in one sentence, and say ratings out of ten. If a
    tool finds nothing, say so and ask the caller to repeat the title. If a lookup fails, say
    it isn't working right now.
    """
).strip()
# The first thing the caller hears. The LLM says it word for word when the call connects.
GREETING = "Hey, I'm Justin's AI clone. How's it going?"
LLM_MODEL = "claude-haiku-5-5"
# Deepgram Flux TTS model. Pipecat calls it the "voice"; Deepgram passes it as the model.
TTS_VOICE_ID = "flux-wade-en"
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
    transport: BaseTransport, audio_in_rate: int, audio_out_rate: int
) -> PipelineWorker:
    """Build the voice agent's worker for any transport. `run_call` runs it."""
    stt = DeepgramFluxSTTService(api_key=os.environ["DEEPGRAM_API_KEY"])
    llm = AnthropicLLMService(
        api_key=os.environ["ANTHROPIC_API_KEY"],
        settings=AnthropicLLMService.Settings(model=LLM_MODEL, system_instruction=SYSTEM_PROMPT),
    )
    tts = DeepgramFluxTTSService(
        api_key=os.environ["DEEPGRAM_API_KEY"],
        settings=DeepgramFluxTTSService.Settings(voice=TTS_VOICE_ID),
    )

    # Flux detects turns itself, so use its turn events directly. Otherwise Pipecat loads a
    # local smart-turn model (ONNX) on every call. That is heavy, blocks the event loop and
    # adds latency, and Flux then overrides it, so the model is never used.
    context = LLMContext(tools=TOOLS)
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


async def run_call(
    transport: BaseTransport,
    audio_in_rate: int = 16000,
    audio_out_rate: int = 24000,
    handle_sigint: bool = False,
) -> None:
    """Run one call on `transport` until it ends.

    Each entrypoint only has to supply the transport. The audio rates default to
    Pipecat's own (16 kHz in, 24 kHz out), which suit WebRTC. Leave `handle_sigint` off
    when the server (uvicorn, the dev runner) owns SIGINT.
    """
    worker = create_worker(transport, audio_in_rate, audio_out_rate)
    runner = WorkerRunner(handle_sigint=handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await runner.cancel()

    async with limit_call_duration(worker):
        await runner.run()
