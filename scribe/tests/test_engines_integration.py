"""Real-engine smoke tests. They download models (~650 MB+), so they only run when
RUN_ENGINE_TESTS=1 is set:

    RUN_ENGINE_TESTS=1 uv run pytest tests/test_engines_integration.py -s
"""

from __future__ import annotations

import os

import numpy as np
import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_ENGINE_TESTS") != "1", reason="set RUN_ENGINE_TESTS=1 to run"
)


def _clips():
    silence = np.zeros(16_000 * 2, dtype=np.float32)
    noise = (np.random.default_rng(0).standard_normal(16_000 * 2) * 0.01).astype(np.float32)
    return [silence, noise]


def test_parakeet_loads_and_does_not_hallucinate(tmp_path):
    from scribe.transcription.parakeet import ParakeetEngine

    engine = ParakeetEngine(models_dir=tmp_path)
    results = engine.transcribe(_clips())
    print(engine.id, engine.device, [r.text for r in results])
    assert len(results) == 2
    assert all(len(r.text.split()) <= 2 for r in results)


def test_whisper_loads():
    pytest.importorskip("faster_whisper")
    from scribe.transcription.whisper import WhisperEngine

    engine = WhisperEngine("tiny", "cpu")
    results = engine.transcribe(_clips(), language="en", vocabulary=["Strahd"])
    print(engine.id, [r.text for r in results])
    assert len(results) == 2
