"""Runs the voice agent locally with Pipecat's development runner.

Run (from the repo root):
  uv run python local.py

Then open http://localhost:7860/client and click Connect to talk to the agent in your browser.
The same server accepts the eval harness at ws://localhost:7860/ws.
"""

import braintrust
from dotenv import load_dotenv
from pipecat.evals.transport import EvalTransportParams
from pipecat.runner.run import main
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import TransportParams

from app.agent import run_call
from app.config import load_deps

load_dotenv(override=True)

# Braintrust project that local and eval runs are logged to (app/server.py logs to the prod one).
BRAINTRUST_PROJECT = "justin-clone-dev"

# create_transport() picks the entry that matches whoever connects: the browser UI
# (webrtc) or the eval harness (eval).
transport_params = {
    "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    "eval": lambda: EvalTransportParams(audio_in_enabled=True, audio_out_enabled=True),
}


async def bot(runner_args: RunnerArguments) -> None:
    """The dev runner calls this once for each connection.

    `runner_args` is made by the runner per connection; it tells `create_transport` what connected.
    Its body sets the starting mode: run with `--runner-body` pointing at a file holding
    `mode: weather` to start in weather mode.
    """
    transport = await create_transport(runner_args, transport_params)
    deps = load_deps(runner_args.body)
    await run_call(transport, deps, handle_sigint=runner_args.handle_sigint)


if __name__ == "__main__":
    braintrust.init_logger(project=BRAINTRUST_PROJECT)
    main()
