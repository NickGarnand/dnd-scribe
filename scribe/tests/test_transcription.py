from __future__ import annotations

import json

import pytest

from scribe.audio import load_audio
from scribe.errors import ScribeError, TranscriptionError
from scribe.pipeline import process_session
from scribe.sessions import SessionStore, Stage
from scribe.transcript import Line, merge_lines
from scribe.transcription.parakeet import words_from_tokens
from tests.helpers import DM, SAM, FakeEngine, FakeLLM, make_campaign, make_session, write_ogg


def test_load_audio_decodes_ogg_opus_to_16k_mono(tmp_path):
    path = tmp_path / "a.ogg"
    write_ogg(path, 1.0)
    audio = load_audio(path)
    assert audio.dtype.name == "float32"
    assert abs(len(audio) - 16_000) < 400  # Opus pre-skip/padding
    assert 0.1 < abs(audio).max() <= 1.0


def test_load_audio_bad_file_is_friendly(tmp_path):
    bad = tmp_path / "bad.ogg"
    bad.write_bytes(b"not audio")
    with pytest.raises(TranscriptionError):
        load_audio(bad)


def test_words_from_tokens_joins_subwords():
    words = words_from_tokens([" Str", "ahd", " smiles", "."], [0.0, 0.2, 0.5, 0.9], None)
    assert [w.text for w in words] == ["Strahd", "smiles."]
    assert words[0].start == 0.0 and words[0].end == 0.2


def test_merge_lines_keeps_interruptions():
    lines = [
        Line(start=0, end=1, speaker="DM", discord_id=DM, text="You enter"),
        Line(start=1.5, end=2, speaker="DM", discord_id=DM, text="the crypt."),
        Line(start=2.2, end=3, speaker="Ireena", discord_id=SAM, text="Wait!"),
        Line(start=3.1, end=4, speaker="DM", discord_id=DM, text="Too late."),
    ]
    merged = merge_lines(lines)
    assert [ln.text for ln in merged] == ["You enter the crypt.", "Wait!", "Too late."]


def test_full_transcription_labels_speakers(settings):
    make_campaign(settings)
    make_session(settings)
    engine = FakeEngine()
    transcript = process_session(
        "s1", settings=settings, engine_factory=lambda s: engine, llm_factory=FakeLLM
    )

    assert [ln.speaker for ln in transcript.lines] == ["DM", "Ireena", "DM"]
    assert transcript.lines[0].start == pytest.approx(1.1, abs=0.05)
    assert transcript.session_number == 1
    assert engine.vocab_seen == ["Strahd"]
    labels = {a.label: a.role for a in transcript.attendees}
    assert labels == {"DM": "dm", "Ireena": "player", "Visitor": "guest"}

    root = settings.sessions_dir / "s1"
    md = (root / "transcript.md").read_text()
    assert "**Ireena:**" in md and "Nick (DM)" in md and "Sam → Ireena" in md
    assert json.loads((root / "transcript.json").read_text())["engine"] == "fake:1"
    assert SessionStore(settings.sessions_dir).get("s1").load_status().stage == Stage.DONE


def test_resume_after_interruption(settings):
    make_campaign(settings)
    utterances = [(DM, i * 2000, 0.6) for i in range(7)]
    make_session(settings, utterances=utterances)
    settings.checkpoint_every = 2

    with pytest.raises(KeyboardInterrupt):
        process_session(
            "s1",
            settings=settings,
            engine_factory=lambda s: FakeEngine(fail_after=4),
            llm_factory=FakeLLM,
        )
    manifest = json.loads((settings.sessions_dir / "s1" / "transcribe_manifest.json").read_text())
    assert len(manifest["results"]) == 4

    engine = FakeEngine()
    transcript = process_session(
        "s1", settings=settings, engine_factory=lambda s: engine, llm_factory=FakeLLM
    )
    assert engine.clips_seen == 3  # only the remaining clips
    assert len(transcript.lines) >= 1

    # A third run has nothing left to transcribe and never loads a model.
    def no_engine(_):
        raise AssertionError("engine should not be loaded")

    process_session("s1", settings=settings, engine_factory=no_engine, llm_factory=FakeLLM)


def test_corrupt_clip_is_skipped(settings):
    make_campaign(settings)
    root = make_session(settings)
    (root / "audio" / SAM / "0000009000.ogg").write_bytes(b"garbage")
    transcript = process_session(
        "s1", settings=settings, engine_factory=lambda s: FakeEngine(), llm_factory=FakeLLM
    )
    assert len(transcript.lines) == 3


def test_empty_session_fails_with_explanation(settings):
    make_campaign(settings)
    root = make_session(settings, utterances=[(DM, 0, 0.5)])
    for f in (root / "audio").rglob("*.ogg"):
        f.unlink()
    with pytest.raises(ScribeError) as err:
        process_session(
            "s1", settings=settings, engine_factory=lambda s: FakeEngine(), llm_factory=FakeLLM
        )
    assert "no recorded audio" in err.value.problem
    status = SessionStore(settings.sessions_dir).get("s1").load_status()
    assert status.stage == Stage.FAILED and status.error["fix"]


def test_missing_campaign_falls_back_to_discord_names(settings):
    make_session(settings)
    transcript = process_session(
        "s1", settings=settings, engine_factory=lambda s: FakeEngine(), llm_factory=FakeLLM
    )
    assert {ln.speaker for ln in transcript.lines} == {"nick", "sammy"}
