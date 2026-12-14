"""Build the engine selected in settings."""

from __future__ import annotations

from scribe.config import EngineName, Settings
from scribe.transcription.base import TranscriptionEngine


def create_engine(settings: Settings) -> TranscriptionEngine:
    # Imports are lazy so a missing optional engine never breaks the other one.
    if settings.transcription_engine == EngineName.WHISPER:
        from scribe.transcription.whisper import WhisperEngine

        return WhisperEngine(settings.whisper_model, settings.asr_device)

    from scribe.transcription.parakeet import ParakeetEngine

    return ParakeetEngine(settings.parakeet_model, settings.asr_device, settings.models_dir)
