"""Starts one agent session for any connection: a browser, the eval harness or a phone call.

Both hosts call `bot()`: the dev runner (local.py) and the production server (app/server.py).
"""

from loguru import logger
from pipecat.evals.transport import EvalTransportParams
from pipecat.runner.types import RunnerArguments, TelnyxCallData
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams

from app.agent import run_agent
from app.config import load_deps

TELEPHONY_SAMPLE_RATE = 8000

# create_transport() picks the entry that matches whoever connects. For Telnyx it also builds
# the serializer from the call's handshake, with auto hang-up on (it needs TELNYX_API_KEY).
TRANSPORT_PARAMS = {
    "telnyx": lambda: FastAPIWebsocketParams(audio_in_enabled=True, audio_out_enabled=True),
    "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    "eval": lambda: EvalTransportParams(audio_in_enabled=True, audio_out_enabled=True),
}


async def bot(runner_args: RunnerArguments) -> None:
    """Run one agent session. Called once for each connection.

    This is the only code that reads `runner_args`. It turns them into what `run_agent`
    takes: the transport, the session's Deps, and the audio rates.
    """
    transport = await create_transport(runner_args, TRANSPORT_PARAMS)
    # For phone calls, create_transport fills in runner_args.call_data from the call's
    # handshake, so read runner_args only after it.
    deps = load_deps(runner_args)
    logger.info(f"Starting bot in mode: {deps.mode}")

    rates = {}
    if isinstance(runner_args.call_data, TelnyxCallData):
        call = runner_args.call_data
        logger.info(f"Call from {call.from_number} to {call.to_number}")
        rates = {
            "audio_in_rate": TELEPHONY_SAMPLE_RATE,
            "audio_out_rate": TELEPHONY_SAMPLE_RATE,
        }

    await run_agent(transport, deps, handle_sigint=runner_args.handle_sigint, **rates)
