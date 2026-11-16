"""Serves the voice agent to Telnyx phone calls.

Telnyx opens a WebSocket to /ws for each call, and each call gets its own agent session
(app/bot.py). The TeXML Bin must set bidirectionalCodec="PCMU" (we reply in PCMU) and
enableReconnect="false" (a reconnect would start a fresh agent mid-call). TELNYX_API_KEY must
be set, so the agent can hang up the call when it ends.

Run (terminal 1, from the repo root):
  uv run uvicorn app.server:app --port 8000

Tunnel (terminal 2):
  ngrok http --domain=<your-domain> 8000

Then call your Telnyx number. Its TeXML Bin points Telnyx at wss://<your-domain>/ws.

Get <your-domain> from the ngrok dashboard.
"""

import sys
from contextlib import asynccontextmanager

import braintrust
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket
from loguru import logger
from pipecat.runner.types import WebSocketRunnerArguments

from app.bot import bot

load_dotenv(override=True)

# loguru logs at DEBUG by default, which is very noisy.
logger.remove()  # drop the default DEBUG sink
logger.add(sys.stderr, level="INFO")  # stderr, INFO and above

# Braintrust project that production calls are logged to (local.py logs to the dev one).
BRAINTRUST_PROJECT = "justin-clone-prod"


@asynccontextmanager
async def lifespan(app: FastAPI):
    braintrust.init_logger(project=BRAINTRUST_PROJECT)
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    return {"ok": True}


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    runner_args = WebSocketRunnerArguments(websocket=websocket)
    await bot(runner_args=runner_args)
