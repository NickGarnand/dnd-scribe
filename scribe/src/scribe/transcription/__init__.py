"""Speech-to-text engines behind one small interface (see ``base.py``)."""

from scribe.transcription.base import EngineResult, TranscriptionEngine, Word
from scribe.transcription.factory import create_engine

__all__ = ["EngineResult", "TranscriptionEngine", "Word", "create_engine"]
