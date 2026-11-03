"""Serves the voice agent in agent.py to Telnyx phone calls.

Telnyx opens a WebSocket to /ws for each call, and each call gets its own agent.
The TeXML Bin must set bidirectionalCodec="PCMU" (we reply in PCMU) and
enableReconnect="false" (a reconnect would start a fresh agent mid-call).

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
from pipecat.runner.utils import parse_telephony_websocket
from pipecat.serializers.telnyx import TelnyxFrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from pipecat.workers.runner import WorkerRunner

from app.agent import create_worker, limit_call_duration

load_dotenv(override=True)

# loguru logs at DEBUG by default, which is very noisy.
logger.remove()  # drop the default DEBUG sink
logger.add(sys.stderr, level="INFO")  # stderr, INFO and above

TELEPHONY_SAMPLE_RATE = 8000


@asynccontextmanager
async def lifespan(app: FastAPI):
    braintrust.init_logger(project="pipecat-demo")
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    return {"ok": True}


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    _, call_data = await parse_telephony_websocket(websocket)
    logger.info(
        f"Call from {call_data.from_number} to {call_data.to_number} "
        f"({call_data.outbound_encoding})"
    )

    # Reply in PCMU, which must match bidirectionalCodec in the TeXML Bin.
    serializer = TelnyxFrameSerializer(
        stream_id=call_data.stream_id,
        outbound_encoding=call_data.outbound_encoding,
        inbound_encoding="PCMU",
        params=TelnyxFrameSerializer.InputParams(auto_hang_up=False),
    )
    transport = FastAPIWebsocketTransport(
        websocket,
        FastAPIWebsocketParams(
            audio_in_enabled=True, audio_out_enabled=True, serializer=serializer
        ),
    )
    worker = create_worker(
        transport,
        audio_in_rate=TELEPHONY_SAMPLE_RATE,
        audio_out_rate=TELEPHONY_SAMPLE_RATE,
    )

    # uvicorn owns SIGINT, so this runner must not install its own handler.
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await runner.cancel()

    async with limit_call_duration(worker):
        await runner.run()
