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
    """Run one agent session. Called once for each connection."""
    transport = await create_transport(runner_args, TRANSPORT_PARAMS)
    # TODO: Add comment about how load_deps must be called after create_transport
    # in order to populate runner_args with certain data from the telephony handshake
    deps = load_deps(runner_args)

    rates = {}
    if isinstance(runner_args.call_data, TelnyxCallData):
        # TODO: Is there a more direct way to ascertain that a call is on Telnyx than
        # looking at call_data? How does create_transport do it? I would expect for
        # there to be some function like get_transport_type(runner_args)
        call = runner_args.call_data
        logger.info(f"Call from {call.from_number} to {call.to_number}")
        rates = {
            "audio_in_rate": TELEPHONY_SAMPLE_RATE,
            "audio_out_rate": TELEPHONY_SAMPLE_RATE,
        }

    await run_agent(transport, deps, handle_sigint=runner_args.handle_sigint, **rates)
