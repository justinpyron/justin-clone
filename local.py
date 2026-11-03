"""Runs the voice agent locally over the Mac's mic and speakers.

Run (from the repo root):
  uv run python local.py
"""

import asyncio
import sys

import braintrust
from dotenv import load_dotenv
from loguru import logger
from pipecat.transports.local.audio import LocalAudioTransport, LocalAudioTransportParams
from pipecat.workers.runner import WorkerRunner

from app.agent import create_worker, limit_call_duration

load_dotenv(override=True)

# loguru logs at DEBUG by default, which is very noisy.
logger.remove()  # drop the default DEBUG sink
logger.add(sys.stderr, level="INFO")  # stderr, INFO and above


async def main() -> None:
    braintrust.init_logger(project="pipecat-demo")
    transport = LocalAudioTransport(
        LocalAudioTransportParams(audio_in_enabled=True, audio_out_enabled=True)
    )
    worker = create_worker(transport, audio_in_rate=16000, audio_out_rate=24000)
    runner = WorkerRunner()
    await runner.add_workers(worker)
    async with limit_call_duration(worker):
        await runner.run()


if __name__ == "__main__":
    asyncio.run(main())
