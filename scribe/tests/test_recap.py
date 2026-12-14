from __future__ import annotations

import json

import pytest

from scribe.errors import ScribeError
from scribe.pipeline import process_session
from scribe.recap.memory import CampaignMemory
from scribe.recap.recap import chunk_lines
from tests.helpers import DM, FakeEngine, FakeLLM, make_campaign, make_session, sample_recap


def test_chunk_lines_respects_line_boundaries():
    text = "\n".join(f"line {i:03d}" for i in range(100))  # 9 chars + newline each
    chunks = chunk_lines(text, 100)
    assert all(len(c) <= 100 for c in chunks)
    assert "\n".join(chunks) == text


def run(settings, llm, sid="s1", **kw):
    return process_session(
        sid,
        settings=settings,
        engine_factory=lambda s: FakeEngine(),
        llm_factory=lambda s: llm,
        **kw,
    )


def test_short_session_single_call_and_all_sections(settings):
    make_campaign(settings)
    make_session(settings)
    llm = FakeLLM()
    run(settings, llm)

    assert [name for name, _ in llm.calls] == ["Recap"]
    prompt = llm.calls[0][1]
    assert "<vocabulary>Strahd</vocabulary>" in prompt
    assert "Sam plays Ireena" in prompt and "Nick: Dungeon Master" in prompt
    assert "first recapped session" in prompt

    md = (settings.sessions_dir / "s1" / "recap.md").read_text()
    for heading in (
        "## Session info",
        "## Play-by-play",
        "## Key moments",
        "## NPCs met",
        "## Places visited",
        "## Open threads and follow-ups",
        "## Takeaways",
        "## DM notes",
        "## Memorable quotes",
    ):
        assert heading in md
    assert "Curse of Strahd, Session 1: Into the Mists" in md
    assert "Sam → **Ireena**" in md and "Nick → **DM**" in md
    assert "Visitor (guest" in md


def test_long_session_is_hierarchical_and_resumes(settings):
    make_campaign(settings)
    make_session(settings, utterances=[(DM, i * 3000, 0.6) for i in range(12)])
    settings.recap_chunk_chars = 60  # force several chunks
    llm = FakeLLM()
    run(settings, llm)
    names = [n for n, _ in llm.calls]
    assert names[-1] == "Recap" and names.count("ChunkNotes") >= 3
    assert '<notes part="1">' in llm.calls[-1][1]

    # Re-running the recap reuses cached notes: only the final call happens again.
    llm2 = FakeLLM()
    run(settings, llm2, force_recap=True)
    assert [n for n, _ in llm2.calls] == ["Recap"]


def test_existing_recap_is_not_rewritten_unless_forced(settings):
    make_campaign(settings)
    make_session(settings)
    run(settings, FakeLLM())
    llm = FakeLLM()
    run(settings, llm)
    assert llm.calls == []


def test_memory_carries_across_sessions(settings):
    make_campaign(settings)
    make_session(settings, "s1")
    run(settings, FakeLLM())
    memory = CampaignMemory.load(settings.memory_dir, "curse-of-strahd")
    assert memory.npcs["ismark"].status == "ally"
    assert memory.timeline[0].session == 1

    # Session 2 sees session 1's memory in its prompt.
    make_session(settings, "s2")
    info_path = settings.sessions_dir / "s2" / "session.json"
    info = json.loads(info_path.read_text())
    info["started_at"] = "2026-12-21T19:00:00Z"
    info_path.write_text(json.dumps(info))
    llm = FakeLLM(recap=sample_recap("Vallaki"))
    run(settings, llm, sid="s2")
    assert "Ismark (ally)" in llm.calls[0][1]
    assert "Session 1 (Into the Mists)" in llm.calls[0][1]
    memory = CampaignMemory.load(settings.memory_dir, "curse-of-strahd")
    assert [t.session for t in memory.timeline] == [1, 2]
    assert memory.npcs["ismark"].first_session == 1 and memory.npcs["ismark"].last_session == 2
    assert (settings.memory_dir / "curse-of-strahd.md").exists()

    # Re-processing session 1 replaces its timeline entry instead of duplicating it.
    run(settings, FakeLLM(recap=sample_recap("Into the Mists (redo)")), force_recap=True)
    memory = CampaignMemory.load(settings.memory_dir, "curse-of-strahd")
    assert [t.title for t in memory.timeline] == ["Into the Mists (redo)", "Vallaki"]


def test_memory_name_normalisation():
    m = CampaignMemory(campaign="x")
    from scribe.recap.models import MemoryNpc, MemoryUpdates

    m.apply(
        MemoryUpdates(
            npcs=[MemoryNpc(name="The Burgomaster", description="a", status="alive")],
            places=[],
            quests=[],
            timeline_entry="t",
        ),
        1,
        "d",
        "T",
    )
    m.apply(
        MemoryUpdates(
            npcs=[MemoryNpc(name="burgomaster", description="b", status="")],
            places=[],
            quests=[],
            timeline_entry="t",
        ),
        2,
        "d",
        "T",
    )
    assert list(m.npcs) == ["burgomaster"]
    assert m.npcs["burgomaster"].status == "alive"  # empty update doesn't wipe it
    assert m.npcs["burgomaster"].description == "b"


def test_missing_api_key_fails_with_fix(settings):
    make_campaign(settings)
    make_session(settings)
    with pytest.raises(ScribeError) as err:
        process_session("s1", settings=settings, engine_factory=lambda s: FakeEngine())
    assert "ANTHROPIC_API_KEY" in err.value.fix
    # The transcript was still saved, so a retry only needs the recap.
    assert (settings.sessions_dir / "s1" / "transcript.md").exists()
