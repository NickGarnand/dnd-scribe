"""Structured shapes Claude fills in (via structured outputs) for notes and recaps.

Asking for JSON that matches these models, instead of free-form Markdown, means:
- every recap always has all eight sections, in the same order;
- the Markdown is rendered by our code, so formatting never drifts;
- campaign memory can be updated reliably from the same response.

Field descriptions are sent to Claude as part of the JSON schema, so they double
as instructions.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Beat(BaseModel):
    time: str = Field(description="Timestamp from the transcript, hh:mm:ss")
    characters: list[str] = Field(description="Characters (or 'DM') involved")
    summary: str = Field(description="What happened, in one or two sentences, past tense")


class Named(BaseModel):
    name: str
    description: str = Field(description="Who/what it is and what happened with it this session")


class Quote(BaseModel):
    speaker: str = Field(description="Character name, or DM")
    text: str = Field(description="The quote, lightly cleaned of filler words only")
    time: str = Field(description="hh:mm:ss")
    context: str = Field(description="Why it was memorable, one short sentence")


class Correction(BaseModel):
    heard: str = Field(description="How the speech recognizer spelled it")
    correct: str = Field(description="The right spelling (from the vocabulary or campaign memory)")


class ChunkNotes(BaseModel):
    """Detailed notes on one slice of a long session (first, map step)."""

    events: list[Beat] = Field(description="Chronological play-by-play of this slice")
    combat: list[str] = Field(description="Fights: who, against what, outcome")
    decisions: list[str] = Field(description="Important choices the party or a character made")
    loot_and_xp: list[str] = Field(description="Items, gold, XP or milestones gained or lost")
    npcs: list[Named]
    places: list[Named]
    open_threads: list[str] = Field(description="Unanswered questions, hooks, promises, plans")
    quotes: list[Quote] = Field(description="Funny, dramatic or characterful lines (max 5)")
    table_notes: list[str] = Field(
        description="Out-of-character observations for the DM: pacing, who was quiet or "
        "engaged, rules questions or disputed rulings, breaks, tech issues"
    )
    name_corrections: list[Correction]


class Scene(BaseModel):
    title: str = Field(description="Short scene title, e.g. 'Ambush on the Old Svalich Road'")
    start: str = Field(description="hh:mm:ss")
    beats: list[Beat]


class KeyMoments(BaseModel):
    combat: list[str]
    decisions: list[str]
    loot_and_xp: list[str]


class Npc(BaseModel):
    name: str
    description: str
    disposition: str = Field(description="Attitude toward the party: friendly, hostile, unknown...")


class OpenThread(BaseModel):
    thread: str
    kind: Literal["quest", "hook", "mystery", "promise", "follow-up"]
    priority: Literal["high", "medium", "low"]


class PlayerNote(BaseModel):
    character: str
    note: str = Field(description="Engagement / spotlight observation, constructive and kind")


class DmNotes(BaseModel):
    pacing: str = Field(description="How the session flowed: slow/fast parts, time spent per scene")
    player_engagement: list[PlayerNote]
    unresolved_rulings: list[str] = Field(description="Rules questions to look up or decide")
    prep_ideas: list[str] = Field(description="Concrete ideas to prepare for next session")


class MemoryNpc(BaseModel):
    name: str
    description: str
    status: str = Field(description="alive, dead, missing, ally, enemy, unknown...")
    location: str | None = None


class MemoryPlace(BaseModel):
    name: str
    description: str


class MemoryQuest(BaseModel):
    name: str
    status: Literal["active", "completed", "failed", "abandoned"]
    summary: str


class MemoryUpdates(BaseModel):
    npcs: list[MemoryNpc] = Field(description="NPCs who appeared or changed this session")
    places: list[MemoryPlace]
    quests: list[MemoryQuest] = Field(description="Quests started, advanced or finished")
    timeline_entry: str = Field(description="One paragraph: this session for the campaign timeline")


class Recap(BaseModel):
    """The final recap (reduce step). The session header is added by our code."""

    title: str = Field(description="An evocative title for the session, max 8 words")
    tldr: str = Field(description="Two or three sentences: the session in a nutshell")
    play_by_play: list[Scene] = Field(description="Chronological, grouped into scenes")
    key_moments: KeyMoments
    npcs_met: list[Npc]
    places_visited: list[Named]
    open_threads: list[OpenThread]
    takeaways: list[str] = Field(description="What the session means for the story and the party")
    dm_notes: DmNotes
    memorable_quotes: list[Quote] = Field(description="The best 3 to 8 lines of the session")
    memory_updates: MemoryUpdates
