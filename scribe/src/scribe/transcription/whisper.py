"""Optional engine: Whisper (large-v3-turbo by default) through faster-whisper.

Pick this when:
- the table speaks a language Parakeet doesn't cover (it handles 25 European ones), or
- you want the recognizer itself to spell your campaign's names right: Whisper can
  be prompted with the campaign vocabulary ("Strahd, Barovia, Ireena...").

Trade-off: much slower on CPU, and GPU acceleration is NVIDIA-only. Install with
``uv sync --extra whisper`` (the setup script offers it).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence

import numpy as np

from scribe.errors import TranscriptionError
from scribe.transcription.base import EngineResult, Word

log = logging.getLogger(__name__)

# Whisper is known to "hear" text in silence. Segments the model itself thinks are
# probably not speech, and that it's unsure about, are dropped.
NO_SPEECH_THRESHOLD = 0.6
LOGPROB_THRESHOLD = -1.0


class WhisperEngine:
    batch_size = 1  # faster-whisper processes one clip at a time here

    def __init__(self, model: str = "large-v3-turbo", device: str = "auto") -> None:
        try:
            import ctranslate2
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise TranscriptionError(
                "The Whisper engine isn't installed.",
                "Run the setup script again and choose Whisper, or run "
                "'uv sync --extra whisper' in the scribe folder. Or set "
                "TRANSCRIPTION_ENGINE=parakeet in .env.",
            ) from exc

        if device == "auto":
            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        if device not in ("cuda", "cpu"):
            log.warning("Whisper only supports cuda or cpu; ASR_DEVICE=%s -> cpu", device)
            device = "cpu"
        # float16 on GPU, int8 on CPU: the standard speed/accuracy sweet spots.
        compute_type = "float16" if device == "cuda" else "int8"
        log.info("Loading Whisper %s on %s (%s)", model, device, compute_type)
        try:
            self._model = WhisperModel(model, device=device, compute_type=compute_type)
        except Exception as exc:
            hint = (
                "On NVIDIA GPUs this usually means the CUDA 12 / cuDNN 9 libraries are missing; "
                "set ASR_DEVICE=cpu to try without the GPU."
                if device == "cuda"
                else "Check your internet connection (the model downloads on first use) and disk space."
            )
            raise TranscriptionError(f"Couldn't load the Whisper model: {exc}", hint) from exc
        self.id = f"whisper:{model}"
        self.device = device

    def transcribe(
        self,
        clips: Sequence[np.ndarray],
        *,
        language: str | None = None,
        vocabulary: Sequence[str] = (),
    ) -> list[EngineResult]:
        prompt = ", ".join(vocabulary) if vocabulary else None
        return [self._one(clip, language, prompt) for clip in clips]

    def _one(self, clip: np.ndarray, language: str | None, prompt: str | None) -> EngineResult:
        segments, _info = self._model.transcribe(
            clip,
            language=language,
            initial_prompt=prompt,
            # Per-clip prompting only: don't let a hallucination in one clip leak
            # into the next via the previous-text condition.
            condition_on_previous_text=False,
            vad_filter=True,
            word_timestamps=True,
            beam_size=5,
        )
        texts: list[str] = []
        words: list[Word] = []
        logprobs: list[float] = []
        for seg in segments:
            if seg.no_speech_prob > NO_SPEECH_THRESHOLD and seg.avg_logprob < LOGPROB_THRESHOLD:
                continue
            texts.append(seg.text.strip())
            logprobs.append(seg.avg_logprob)
            for w in seg.words or []:
                words.append(Word(text=w.word.strip(), start=float(w.start), end=float(w.end)))
        confidence = math.exp(sum(logprobs) / len(logprobs)) if logprobs else None
        return EngineResult(
            text=" ".join(t for t in texts if t), words=words, confidence=confidence
        )
