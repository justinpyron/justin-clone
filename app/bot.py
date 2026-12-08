"""The single entry point for every connection: a phone call, a local call, or the eval harness.

Both hosts call `bot()` once per connection:
- Production server (app/server.py)
- Dev runner (local.py)

Keep the name `bot()`: Pipecat's dev runner looks it up by that name in local.py. An import
alias there would also work, but following Pipecat's convention is clearer.

This file and app/agent.py exist to split two different pieces of logic: connection details
with clients live here, and agent logic lives in app/agent.py. `bot()` is the only code
that reads `runner_args`. It turns the details in them, like the kind of connection and the
call's phone numbers, into a transport, the session's ToolDeps, and its PipelineConfig. The
dialed number picks the call profile (app/session/call_profiles.py). Then it calls `run_agent`,
which builds the agent from them and runs it until the session ends.
"""

import os
from pathlib import Path

from loguru import logger
from pipecat.evals.transport import EvalTransportParams
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams

from app.agent import run_agent
from app.session.pipeline_config import build_pipeline_config
from app.session.tool_deps import build_tool_deps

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
    deps = build_tool_deps(runner_args)
    pipeline_config = build_pipeline_config(runner_args)
    if deps.from_number and deps.to_number:
        logger.info(f"Call from {deps.from_number} to {deps.to_number}")
    logger.info(f"Starting bot in mode: {deps.mode}")
    logger.info(f"Pipeline config: {pipeline_config}")
    # Where to save each call's transcript and model messages. Unset or empty saves nothing.
    call_records_dir = os.environ.get("CALL_RECORDS_DIR")

    try:
        await run_agent(
            transport=transport,
            deps=deps,
            pipeline_config=pipeline_config,
            call_records_dir=Path(call_records_dir) if call_records_dir else None,
            handle_sigint=runner_args.handle_sigint,
        )
    finally:
        await deps.aclose()
