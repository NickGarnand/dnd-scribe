"""The interface every transcription engine implements.

Engines only turn short audio clips into text. Everything else (finding the
clips, batching, saving progress so a crash can resume, merging speakers) lives
in ``scribe.pipeline`` above the engine, so adding a new engine (Cohere
Transcribe, Qwen3-ASR, a cloud API...) means implementing one method.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Protocol, runtime_checkable

import numpy as np


@dataclass
class Word:
    text: str
    start: float  # seconds from the start of the clip
    end: float


@dataclass
class EngineResult:
    text: str
    words: list[Word] = field(default_factory=list)
    # 0..1 where the engine provides it (used to flag shaky lines in the transcript).
    confidence: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> EngineResult:
        return cls(
            text=data.get("text", ""),
            words=[Word(**w) for w in data.get("words", [])],
            confidence=data.get("confidence"),
        )


@runtime_checkable
class TranscriptionEngine(Protocol):
    #: Short id saved in the transcript, e.g. "parakeet:nemo-parakeet-tdt-0.6b-v3".
    id: str
    #: How many clips to hand over at once. Engines that batch well (GPU) want more.
    batch_size: int

    def transcribe(
        self,
        clips: Sequence[np.ndarray],
        *,
        language: str | None = None,
        vocabulary: Sequence[str] = (),
    ) -> list[EngineResult]:
        """Transcribe mono 16 kHz float32 clips. Returns one result per clip, in order.

        ``vocabulary`` is a hint (campaign names); engines that can't use it ignore it.
        """
        ...
