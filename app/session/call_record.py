"""One call's record: what was said and what the LLM saw, saved as JSON when the call ends."""

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pipecat.processors.aggregators.llm_context import LLMContext, LLMSpecificMessage
from pipecat.processors.aggregators.llm_response_universal import (
    AssistantTurnStoppedMessage,
    UserTurnStoppedMessage,
)


@dataclass
class Turn:
    """One spoken turn: who said what, and when."""

    speaker: Literal["user", "bot"]
    content: str
    started_at: str  # ISO 8601, from Pipecat
    offset_seconds: float  # from the start of the call
    interrupted: bool = False


@dataclass
class CallRecord:
    """Collects one call's spoken turns, then saves them with the LLM's messages.

    It saves two files because they answer different questions:
    - transcript.json: what was said, and when. Built from the turn events.
    - model_messages.json: what the LLM saw and did, tool calls included. Read from the
      LLMContext, which has no timing and can be rewritten mid-call, so it can't be the transcript.
    """

    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    turns: list[Turn] = field(default_factory=list)

    def add_user_turn(self, message: UserTurnStoppedMessage) -> None:
        if message.content:
            self._add_turn("user", message.content, message.timestamp)

    def add_bot_turn(self, message: AssistantTurnStoppedMessage) -> None:
        # The content is empty if the user interrupted before the bot said anything.
        if message.content:
            self._add_turn("bot", message.content, message.timestamp, message.interrupted)

    def _add_turn(
        self,
        speaker: Literal["user", "bot"],
        content: str,
        timestamp: str,
        interrupted: bool = False,
    ) -> None:
        offset = datetime.fromisoformat(timestamp) - self.started_at
        self.turns.append(
            Turn(
                speaker=speaker,
                content=content,
                started_at=timestamp,
                offset_seconds=round(offset.total_seconds(), 3),
                interrupted=interrupted,
            )
        )

    def save(
        self,
        call_records_dir: Path,
        context: LLMContext,
        system_instruction: str,
    ) -> Path:
        """Write transcript.json and model_messages.json to a new folder in `call_records_dir`.

        Returns the folder. Its name starts with the call's start time, so folders sort in order.
        """
        folder = call_records_dir / f"{self.started_at:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"
        folder.mkdir(parents=True)

        transcript = {
            "call_started_at": self.started_at.isoformat(),
            "turns": [asdict(turn) for turn in self.turns],
        }
        # The context doesn't hold the system prompt (the LLM service does), so add it first.
        # Skip messages in an LLM's own format: they aren't plain dicts, so they aren't JSON.
        model_messages = [
            {"role": "system", "content": system_instruction},
            *(m for m in context.get_messages() if not isinstance(m, LLMSpecificMessage)),
        ]

        (folder / "transcript.json").write_text(json.dumps(transcript, indent=4))
        (folder / "model_messages.json").write_text(json.dumps(model_messages, indent=4))
        return folder
