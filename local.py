"""Runs the voice agent locally with Pipecat's development runner.

Run (from the repo root):
  uv run python local.py

Then open http://localhost:7860/client and click Connect to talk to the agent in your browser.
The same server accepts the eval harness at ws://localhost:7860/ws.

The runner calls `bot()` once for each connection. Local sessions have no dialed number, so they
get the default call profile (app/session/call_profiles.py). To give eval sessions a number's
profile, pass `--runner-body` a YAML file that sets `to_number` to a number in PROFILES. Quote the
number, or YAML reads it as an integer. Browser sessions don't read this file.
"""

import braintrust
from dotenv import load_dotenv
from pipecat.runner.run import main

from app.bot import bot  # noqa: F401  (the Pipecat dev runner finds and calls `bot` in this module)

load_dotenv(override=True)

# Braintrust project that local and eval runs are logged to (app/server.py logs to the prod one).
BRAINTRUST_PROJECT = "justin-clone-dev"


if __name__ == "__main__":
    braintrust.init_logger(project=BRAINTRUST_PROJECT)
    main()
