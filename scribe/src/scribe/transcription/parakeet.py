"""Default engine: NVIDIA Parakeet TDT 0.6B v3 through onnx-asr.

Why this engine (see research/transcription-engine-comparison.md):
- ~6.3% English WER, better than Whisper large-v3.
- Runs through ONNX Runtime: tens of times faster than real time on a normal CPU,
  no PyTorch, and GPU acceleration on NVIDIA (CUDA) and AMD/Intel (DirectML).
- Its decoder doesn't invent text during silence, which matters because each
  player's track is mostly silence.

Model weights: CC-BY-4.0, (c) NVIDIA. Credited in NOTICE.md and the About page.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from scribe.errors import TranscriptionError
from scribe.transcription.base import EngineResult, Word

log = logging.getLogger(__name__)

# Order matters: first available wins in "auto" mode.
_PROVIDER_BY_DEVICE = {
    "cuda": ["CUDAExecutionProvider"],
    "directml": ["DmlExecutionProvider"],
    "coreml": ["CoreMLExecutionProvider"],
    "cpu": ["CPUExecutionProvider"],
}


def pick_providers(device: str) -> list[str]:
    """Translate ASR_DEVICE into ONNX Runtime execution providers, always ending with CPU."""
    import onnxruntime as ort

    available = set(ort.get_available_providers())
    if device == "auto":
        wanted = ["CUDAExecutionProvider", "DmlExecutionProvider", "CoreMLExecutionProvider"]
    else:
        wanted = _PROVIDER_BY_DEVICE.get(device.lower(), [])
        missing = [p for p in wanted if p not in available]
        if missing and device.lower() != "cpu":
            log.warning(
                "ASR_DEVICE=%s was requested but %s isn't available; using the CPU instead. "
                "Install the matching extra (gpu or directml) to enable it.",
                device,
                ", ".join(missing),
            )
    chosen = [p for p in wanted if p in available]
    return [*chosen, "CPUExecutionProvider"] if "CPUExecutionProvider" not in chosen else chosen


def words_from_tokens(
    tokens: Sequence[str], starts: Sequence[float], ends: Sequence[float] | None
) -> list[Word]:
    """Join subword tokens into words. A token beginning with a space starts a new word."""
    words: list[Word] = []
    for i, token in enumerate(tokens):
        start = float(starts[i])
        end = float(ends[i]) if ends is not None else start
        if not words or token.startswith(" "):
            text = token.strip()
            if text:
                words.append(Word(text=text, start=start, end=end))
            continue
        words[-1].text += token
        words[-1].end = end
    return words


class ParakeetEngine:
    batch_size = 8

    def __init__(
        self,
        model: str = "nemo-parakeet-tdt-0.6b-v3",
        device: str = "auto",
        models_dir: Path | None = None,
        quantization: str | None = "int8",
    ) -> None:
        try:
            import onnx_asr
        except ImportError as exc:  # pragma: no cover - depends on install
            raise TranscriptionError(
                "The Parakeet transcription engine (onnx-asr) isn't installed.",
                "Run the setup script again, or set TRANSCRIPTION_ENGINE=whisper in .env.",
            ) from exc

        providers = pick_providers(device)
        # int8 keeps the download at ~650 MB and is ~2x faster on CPU with a
        # negligible accuracy cost; on a GPU full precision is just as fast.
        if providers[0] != "CPUExecutionProvider":
            quantization = None
            self.batch_size = 16
        path = models_dir / f"{model}-{quantization or 'fp32'}" if models_dir else None
        log.info(
            "Loading %s (%s) on %s. The first run downloads the model.",
            model,
            quantization or "full precision",
            providers[0],
        )
        try:
            asr = onnx_asr.load_model(
                model, path=path, quantization=quantization, providers=providers
            )
        except Exception as exc:
            raise TranscriptionError(
                f"Couldn't load the Parakeet speech model: {exc}",
                "The first run downloads about 650 MB from Hugging Face. Check your internet "
                "connection and free disk space, then try again.",
            ) from exc
        self._asr = asr.with_timestamps()
        self.id = f"parakeet:{model}:{quantization or 'fp32'}"
        self.device = providers[0]

    def transcribe(
        self,
        clips: Sequence[np.ndarray],
        *,
        language: str | None = None,
        vocabulary: Sequence[str] = (),
    ) -> list[EngineResult]:
        # Parakeet v3 detects the language itself and has no prompt/vocabulary
        # biasing; Claude fixes misheard names later using the campaign vocabulary.
        if not clips:
            return []
        results = self._asr.recognize(list(clips), sample_rate=16_000)
        out: list[EngineResult] = []
        for r in results:
            words: list[Word] = []
            if r.tokens and r.timestamps:
                words = words_from_tokens(r.tokens, r.timestamps, r.end_timestamps)
            confidence = None
            if r.logprobs:
                # Mean token probability: a simple, engine-agnostic "how sure" score.
                confidence = float(math.exp(sum(r.logprobs) / len(r.logprobs)))
            out.append(EngineResult(text=r.text.strip(), words=words, confidence=confidence))
        return out
