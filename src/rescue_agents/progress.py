"""What a run has done so far, saved after every ticket so it can carry on another day."""

import os
import pickle
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from rescue_agents.records import BookingRecords
from rescue_agents.team import Memory


@dataclass(eq=False)
class Usage(BaseCallbackHandler):
    """Counts every model call as it happens, with the cost OpenRouter reported."""

    calls: int = 0
    failed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    models: set[str] = field(default_factory=set)
    days: Counter[date] = field(default_factory=Counter)  # answered calls on each UTC day

    def on_llm_end(self, response: LLMResult, **kwargs) -> None:
        message = response.generations[0][0].message
        used = message.usage_metadata or {}
        self.calls += 1
        self.input_tokens += used.get("input_tokens", 0)
        self.output_tokens += used.get("output_tokens", 0)
        self.cost_usd += message.response_metadata.get("cost") or 0
        self.models.add(message.response_metadata.get("model_name", "unknown"))
        self.days[datetime.now(UTC).date()] += 1

    def on_llm_error(self, error: BaseException, **kwargs) -> None:
        self.failed += 1


@dataclass
class Progress:
    """The booking records and the conversations are saved together, so a ticket carries on with
    both. If the run is killed while a ticket is being worked on, its agent may repeat a call that
    the records already have. The records refuse the second one, so nothing happens twice."""

    records: BookingRecords
    model: str = ""  # the one named in .env when the run began
    started: datetime = field(default_factory=lambda: datetime.now(UTC))
    memory: Memory = field(default_factory=Memory)
    usage: Usage = field(default_factory=Usage)
    failed: dict[str, str] = field(default_factory=dict)  # tickets that hit an error, and which

    def save(self, path: Path) -> None:
        """Write to a second file first, so that a crash never leaves half a file."""
        path.parent.mkdir(exist_ok=True)
        new = path.with_suffix(".new")
        new.write_bytes(pickle.dumps(self))
        for wait in (0.1, 0.5, 2):  # Windows refuses while a virus scanner has the file open
            try:
                return os.replace(new, path)
            except PermissionError:
                time.sleep(wait)
        os.replace(new, path)

    @staticmethod
    def load(path: Path) -> "Progress":
        """Only for a file that `save` wrote on this computer. Git ignores it, so it is never
        someone else's: a pickle can run code when it is opened."""
        return pickle.loads(path.read_bytes())
