"""Services the eval harness builds for the `factory:` entries in evals/blocks/.

The harness imports this module, so run `pipecat eval` from the repo root with `PYTHONPATH=.`.
"""

import os

from pipecat.services.openai.responses.llm import (
    OpenAIResponsesHttpLLMService,
    OpenAIResponsesReasoningConfig,
)


def openai_llm(config: dict) -> OpenAIResponsesHttpLLMService:
    """An OpenAI LLM for the judge or the simulated caller. `config` is the block that names it.

    It uses OpenAI's Responses API, the only one that takes tools with reasoning on. The caller
    needs both: it hangs up with a tool call.
    """
    return OpenAIResponsesHttpLLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        settings=OpenAIResponsesHttpLLMService.Settings(
            model=config["model"],
            reasoning=OpenAIResponsesReasoningConfig(effort=config["reasoning_effort"]),
        ),
    )
