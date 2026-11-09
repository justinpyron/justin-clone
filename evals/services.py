"""Services the eval harness builds for the `factory:` entries in the scenario files.

The harness imports this module, so run `pipecat eval` from the repo root with `PYTHONPATH=.`.
"""

import os

from pipecat.services.openai.llm import OpenAILLMService


def judge(config: dict) -> OpenAILLMService:
    """The LLM that judges `eval:` criteria. `config` is the `judge.eval:` block."""
    return OpenAILLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAILLMService.Settings(model=config["model"], extra=config.get("extra") or {}),
    )
