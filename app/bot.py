"""The single entry point for every connection: a phone call, a local call, or the eval harness.

Both hosts call `bot()` once per connection:
- Production server (app/server.py)
- Dev runner (local.py)

Keep the name `bot()`: Pipecat's dev runner looks it up by that name in local.py. An import
alias there would also work, but following Pipecat's convention is clearer.

This file and app/agent.py exist to split two different pieces of logic: connection details
with clients live here, and conversation logic lives in app/agent.py. `bot()` is the only code
that reads `runner_args`. It turns the details in them, like the kind of connection and the
call's phone numbers, into a transport, the session's Deps, and the audio rates. Then it calls
`run_agent`, which builds the agent from them and runs it until the session ends.
"""

from loguru import logger
from pipecat.evals.transport import EvalTransportParams
from pipecat.runner.types import RunnerArguments, TelnyxCallData
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams

from app.agent import run_agent
from app.deps import build_deps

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
    # For phone calls, create_transport fills in runner_args.call_data from the call's
    # handshake, so read runner_args only after it.
    deps = build_deps(runner_args)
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
