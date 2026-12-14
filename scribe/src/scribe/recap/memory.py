"""Running campaign memory: NPCs, places, quests and a timeline across sessions.

Stored per campaign in ``data/memory/<campaign>.json`` (plus a readable
``.md`` copy). Each recap reads it, so Claude knows who "the burgomaster" is in
session 12, spells names consistently, and can tell a new NPC from a returning one.
Each recap then writes back what changed.

Merging is done here in code (not by Claude) so it's predictable and safe to
repeat: re-processing a session replaces that session's timeline entry instead
of adding a duplicate, and nothing is ever deleted.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from scribe.jsonio import read_json, write_json_atomic, write_text_atomic
from scribe.recap.models import MemoryUpdates

# Keep the memory sent to Claude bounded, so very long campaigns don't crowd
# out the transcript. The most recently seen entries are kept first.
PROMPT_CHAR_BUDGET = 40_000


def _key(name: str) -> str:
    """Normalise names so 'The Burgomaster' and 'burgomaster' are the same entry."""
    name = re.sub(r"^(the|a|an)\s+", "", name.strip().lower())
    return re.sub(r"[^a-z0-9]+", " ", name).strip()


class Entry(BaseModel):
    name: str
    description: str
    status: str | None = None
    location: str | None = None
    first_session: int | None = None
    last_session: int | None = None


class TimelineEntry(BaseModel):
    session: int
    date: str
    title: str
    summary: str


class CampaignMemory(BaseModel):
    campaign: str
    updated_at: datetime | None = None
    npcs: dict[str, Entry] = Field(default_factory=dict)
    places: dict[str, Entry] = Field(default_factory=dict)
    quests: dict[str, Entry] = Field(default_factory=dict)
    timeline: list[TimelineEntry] = Field(default_factory=list)

    # --- persistence -------------------------------------------------------------
    @classmethod
    def load(cls, memory_dir: Path, campaign: str) -> CampaignMemory:
        raw = read_json(memory_dir / f"{campaign}.json")
        return cls.model_validate(raw) if raw else cls(campaign=campaign)

    def save(self, memory_dir: Path) -> Path:
        self.updated_at = datetime.now(UTC)
        path = memory_dir / f"{self.campaign}.json"
        write_json_atomic(path, self.model_dump(mode="json"))
        write_text_atomic(memory_dir / f"{self.campaign}.md", self.to_markdown())
        return path

    @property
    def is_empty(self) -> bool:
        return not (self.npcs or self.places or self.quests or self.timeline)

    # --- merging -----------------------------------------------------------------
    def apply(self, updates: MemoryUpdates, session: int, date: str, title: str) -> None:
        for npc in updates.npcs:
            self._upsert(self.npcs, npc.name, npc.description, session, npc.status, npc.location)
        for place in updates.places:
            self._upsert(self.places, place.name, place.description, session)
        for quest in updates.quests:
            self._upsert(self.quests, quest.name, quest.summary, session, quest.status)
        self.timeline = [t for t in self.timeline if t.session != session]
        self.timeline.append(
            TimelineEntry(session=session, date=date, title=title, summary=updates.timeline_entry)
        )
        self.timeline.sort(key=lambda t: t.session)

    def forget_session(self, session: int) -> bool:
        """Undo what a deleted session added: its timeline entry, and NPCs, places
        and quests that appeared *only* in that session. Entries other sessions also
        touched are kept, since their text can't be un-merged. Returns True if
        anything changed."""
        before = (len(self.timeline), len(self.npcs), len(self.places), len(self.quests))
        self.timeline = [t for t in self.timeline if t.session != session]
        for table in (self.npcs, self.places, self.quests):
            for key in [
                k for k, e in table.items() if e.first_session == e.last_session == session
            ]:
                del table[key]
        return before != (len(self.timeline), len(self.npcs), len(self.places), len(self.quests))

    @staticmethod
    def _upsert(
        table: dict[str, Entry],
        name: str,
        description: str,
        session: int,
        status: str | None = None,
        location: str | None = None,
    ) -> None:
        key = _key(name)
        if not key:
            return
        existing = table.get(key)
        if existing is None:
            table[key] = Entry(
                name=name.strip(),
                description=description,
                status=status,
                location=location,
                first_session=session,
                last_session=session,
            )
            return
        # Newer information wins, but never wipe a field with an empty value.
        existing.description = description or existing.description
        existing.status = status or existing.status
        existing.location = location or existing.location
        existing.last_session = max(existing.last_session or session, session)
        existing.first_session = min(existing.first_session or session, session)

    # --- rendering -----------------------------------------------------------------
    def to_prompt_text(self, before_session: int | None = None) -> str:
        """Memory as compact text for Claude, most recently relevant first, within budget.

        ``before_session`` hides the session being recapped (when re-processing), so
        Claude doesn't treat this session's own NPCs as already known.
        """
        empty = "(No campaign memory yet: this is the first recapped session.)"
        if self.is_empty:
            return empty

        def visible(e: Entry) -> bool:
            return before_session is None or (e.first_session or 0) < before_session

        def section(title: str, table: dict[str, Entry]) -> list[str]:
            rows = sorted(
                (e for e in table.values() if visible(e)),
                key=lambda e: -(e.last_session or 0),
            )
            lines = [f"## {title}"]
            for e in rows:
                extra = ", ".join(x for x in (e.status, e.location) if x)
                lines.append(f"- {e.name}{f' ({extra})' if extra else ''}: {e.description}")
            return lines if rows else []

        parts = [
            *section("Quests", self.quests),
            *section("NPCs", self.npcs),
            *section("Places", self.places),
        ]
        timeline = [
            t for t in self.timeline if before_session is None or t.session < before_session
        ]
        if timeline:
            parts.append("## Story so far")
            parts += [f"- Session {t.session} ({t.title}): {t.summary}" for t in timeline[-10:]]

        if not parts:
            return empty
        text = "\n".join(parts)
        return text if len(text) <= PROMPT_CHAR_BUDGET else text[:PROMPT_CHAR_BUDGET] + "\n…"

    def to_markdown(self) -> str:
        out = [f"# Campaign memory: {self.campaign}", ""]
        for title, table in (("Quests", self.quests), ("NPCs", self.npcs), ("Places", self.places)):
            out += [f"## {title}", ""]
            if not table:
                out += ["_None yet._", ""]
            for e in sorted(table.values(), key=lambda e: e.name.lower()):
                extra = " · ".join(x for x in (e.status, e.location) if x)
                seen = f"sessions {e.first_session}–{e.last_session}"
                out.append(
                    f"- **{e.name}**{f' ({extra})' if extra else ''}: {e.description} _({seen})_"
                )
            out.append("")
        out += ["## Timeline", ""]
        for t in self.timeline:
            out += [f"### Session {t.session}: {t.title} ({t.date})", "", t.summary, ""]
        return "\n".join(out)
