"""Shared test helpers: fake sessions with real Ogg/Opus audio, and a fake engine."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import soundfile as sf

from scribe.campaigns import Campaign, CampaignStore, Player
from scribe.sessions import Participant, SessionInfo
from scribe.transcription.base import EngineResult, Word

DM = "111111111111111111"
SAM = "222222222222222222"
GUEST = "333333333333333333"


def write_ogg(path, seconds: float, freq: float = 440.0) -> None:
    """A real 48 kHz stereo Ogg/Opus file like the recorder writes."""
    t = np.arange(int(48_000 * seconds)) / 48_000
    tone = (0.2 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.stack([tone, tone], axis=1), 48_000, format="OGG", subtype="OPUS")


def make_campaign(settings) -> Campaign:
    campaign = Campaign(
        name="Curse of Strahd",
        dm={"discord_id": DM, "name": "Nick"},
        players=[Player(discord_id=SAM, name="Sam", character="Ireena")],
        vocabulary=["Strahd"],
    )
    return CampaignStore(settings.campaigns_dir).save(campaign)


def make_session(settings, sid="s1", utterances=None):
    """utterances: list of (discord_id, offset_ms, seconds)."""
    root = settings.sessions_dir / sid
    utterances = utterances or [(DM, 1000, 1.0), (SAM, 2500, 0.8), (DM, 4000, 1.2)]
    for discord_id, offset, seconds in utterances:
        write_ogg(root / "audio" / discord_id / f"{offset:010d}.ogg", seconds)
    info = SessionInfo(
        id=sid,
        campaign="curse-of-strahd",
        started_at=datetime(2026, 12, 14, 19, 0, tzinfo=UTC),
        ended_at=datetime(2026, 12, 14, 22, 0, tzinfo=UTC),
        state="recorded",
        participants={
            DM: Participant(display_name="nick"),
            SAM: Participant(display_name="sammy"),
            GUEST: Participant(display_name="Visitor"),
        },
    )
    (root / "session.json").write_text(info.model_dump_json())
    return root


class FakeEngine:
    """Returns predictable text: '<speaker-ish> said <n>' based on clip length."""

    id = "fake:1"
    batch_size = 2

    def __init__(self, fail_after: int | None = None):
        self.calls = 0
        self.clips_seen = 0
        self.fail_after = fail_after
        self.vocab_seen = None

    def transcribe(self, clips, *, language=None, vocabulary=()):
        self.calls += 1
        self.vocab_seen = list(vocabulary)
        out = []
        for clip in clips:
            if self.fail_after is not None and self.clips_seen >= self.fail_after:
                raise KeyboardInterrupt  # simulate the app being closed mid-run
            self.clips_seen += 1
            secs = len(clip) / 16_000
            out.append(
                EngineResult(
                    text=f"line {self.clips_seen} ({secs:.1f}s)",
                    words=[Word("line", 0.1, 0.4), Word(str(self.clips_seen), 0.5, secs - 0.1)],
                    confidence=0.9,
                )
            )
        return out


# --- fake Claude ---------------------------------------------------------------
from scribe.recap.models import (  # noqa: E402
    Beat,
    ChunkNotes,
    DmNotes,
    KeyMoments,
    MemoryNpc,
    MemoryPlace,
    MemoryQuest,
    MemoryUpdates,
    Named,
    Npc,
    OpenThread,
    PlayerNote,
    Quote,
    Recap,
    Scene,
)


def sample_notes(n: int = 1) -> ChunkNotes:
    return ChunkNotes(
        events=[Beat(time="00:00:01", characters=["DM"], summary=f"Part {n} began.")],
        combat=[],
        decisions=[f"Decision {n}"],
        loot_and_xp=[],
        npcs=[Named(name="Ismark", description="Burgomaster's son")],
        places=[],
        open_threads=[],
        quotes=[],
        table_notes=[],
        name_corrections=[],
    )


def sample_recap(title: str = "Into the Mists") -> Recap:
    return Recap(
        title=title,
        tldr="The party entered Barovia.",
        play_by_play=[
            Scene(
                title="Arrival",
                start="00:00:01",
                beats=[Beat(time="00:00:01", characters=["Ireena"], summary="Mist rolled in.")],
            )
        ],
        key_moments=KeyMoments(
            combat=["Wolves ambushed the party"], decisions=[], loot_and_xp=["50 gp"]
        ),
        npcs_met=[Npc(name="Ismark", description="Burgomaster's son", disposition="friendly")],
        places_visited=[Named(name="Village of Barovia", description="Gloomy village")],
        open_threads=[OpenThread(thread="Escort Ireena to Vallaki", kind="quest", priority="high")],
        takeaways=["Strahd is watching."],
        dm_notes=DmNotes(
            pacing="Slow start, strong finish.",
            player_engagement=[PlayerNote(character="Ireena", note="Great roleplay.")],
            unresolved_rulings=["Can you dash while grappled?"],
            prep_ideas=["Prepare the Vallaki gate guards."],
        ),
        memorable_quotes=[
            Quote(speaker="Ireena", text="I'm not going in first.", time="00:00:02", context="Fear")
        ],
        memory_updates=MemoryUpdates(
            npcs=[MemoryNpc(name="Ismark", description="Son of the burgomaster", status="ally")],
            places=[MemoryPlace(name="Village of Barovia", description="Gloomy village")],
            quests=[
                MemoryQuest(name="Escort Ireena", status="active", summary="Take her to Vallaki")
            ],
            timeline_entry="The party arrived in Barovia and met Ismark.",
        ),
    )


class FakeLLM:
    def __init__(self, settings=None, recap: Recap | None = None):
        self.calls: list[tuple[str, str]] = []  # (schema name, prompt)
        self.recap = recap or sample_recap()

    def structured(self, *, system, prompt, schema, effort="medium"):
        self.calls.append((schema.__name__, prompt))
        if schema is ChunkNotes:
            return sample_notes(len(self.calls))
        return self.recap
