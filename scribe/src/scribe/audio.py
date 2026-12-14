"""Audio loading for the transcription engines.

Every engine wants the same thing: mono, 16 kHz, float32 samples in [-1, 1].
The recorder stores 48 kHz stereo Ogg/Opus, so we decode with libsndfile (bundled
in the ``soundfile`` wheel, Opus support included) and resample with soxr. No
ffmpeg install is needed on the DM's PC.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf
import soxr

from scribe.errors import TranscriptionError

TARGET_RATE = 16_000


def load_audio(path: Path) -> np.ndarray:
    """Decode an audio file to mono 16 kHz float32. Raises TranscriptionError if unreadable."""
    try:
        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    except (sf.LibsndfileError, RuntimeError, OSError) as exc:
        raise TranscriptionError(
            f"Couldn't read the audio file {path.name}: {exc}",
            "The file may be damaged (for example if the PC lost power while recording). "
            "It will be skipped; the rest of the session is unaffected.",
        ) from exc
    mono = data.mean(axis=1)  # stereo -> mono; Discord voice is effectively mono anyway
    if rate != TARGET_RATE:
        mono = soxr.resample(mono, rate, TARGET_RATE, quality="HQ")
    return np.ascontiguousarray(mono, dtype=np.float32)


def duration_seconds(samples: np.ndarray) -> float:
    return len(samples) / TARGET_RATE
