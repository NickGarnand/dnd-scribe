"""The merged, speaker-labelled transcript of a session, and its Markdown/JSON forms.

Each recorded utterance already belongs to one Discord user (one track per
player), so building the transcript is just: put every utterance on the session
timeline, label it with the character name, sort by time, and merge a speaker's
back-to-back fragments into one readable line.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from scribe.campaigns import Campaign
from scribe.jsonio import write_json_atomic, write_text_atomic
from scribe.sessions import SessionInfo

# A speaker's consecutive utterances closer together than this become one line.
MERGE_GAP_SECONDS = 1.5
# Lines the engine was unsure about are marked so the DM (and Claude) know.
LOW_CONFIDENCE = 0.45


class Attendee(BaseModel):
    discord_id: str
    player: str
    character: str | None = None
    label: str  # what appears in the transcript: "DM" or the character name
    role: str = "player"  # "dm" | "player" | "guest"


class Line(BaseModel):
    start: float  # seconds from session start
    end: float
    speaker: str
    discord_id: str
    text: str
    confidence: float | None = None


class Transcript(BaseModel):
    session_id: str
    campaign_slug: str
    campaign_name: str
    session_number: int | None = None
    started_at: datetime
    ended_at: datetime | None = None
    engine: str
    attendees: list[Attendee] = Field(default_factory=list)
    lines: list[Line] = Field(default_factory=list)
    interrupted: bool = False

    @property
    def duration_seconds(self) -> float:
        if self.ended_at:
            return max(0.0, (self.ended_at - self.started_at).total_seconds())
        return self.lines[-1].end if self.lines else 0.0

    # --- rendering -----------------------------------------------------------
    def to_markdown(self) -> str:
        title = f"{self.campaign_name}: Session {self.session_number or '?'} transcript"
        date = self.started_at.astimezone().strftime("%A, %B %d, %Y")
        people = ", ".join(
            f"{a.player} (DM)"
            if a.role == "dm"
            else (f"{a.player} (guest)" if a.role == "guest" else f"{a.player} → {a.label}")
            for a in self.attendees
        )
        out = [
            f"# {title}",
            "",
            f"- **Date:** {date}",
            f"- **Length:** {format_clock(self.duration_seconds, short=True)}",
            f"- **At the table:** {people or 'unknown'}",
            f"- **Transcribed with:** {self.engine}",
        ]
        if self.interrupted:
            out.append("- **Note:** the recording was interrupted, so the end may be missing.")
        out += ["", "_Lines marked (?) were hard to make out._", "", "---", ""]
        for line in self.lines:
            unsure = (
                " (?)" if line.confidence is not None and line.confidence < LOW_CONFIDENCE else ""
            )
            out.append(f"`[{format_clock(line.start)}]` **{line.speaker}:** {line.text}{unsure}")
            out.append("")
        return "\n".join(out)

    def to_prompt_text(self) -> str:
        """Compact form for Claude: one '[hh:mm:ss] Speaker: text' per line."""
        return "\n".join(f"[{format_clock(ln.start)}] {ln.speaker}: {ln.text}" for ln in self.lines)

    def save(self, folder: Path) -> tuple[Path, Path]:
        json_path, md_path = folder / "transcript.json", folder / "transcript.md"
        write_json_atomic(json_path, self.model_dump(mode="json"))
        write_text_atomic(md_path, self.to_markdown())
        return json_path, md_path

    @classmethod
    def load(cls, folder: Path) -> Transcript:
        return cls.model_validate_json((folder / "transcript.json").read_text(encoding="utf-8"))


def format_clock(seconds: float, short: bool = False) -> str:
    total = int(max(0, seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if short:
        return f"{h}h {m:02d}m" if h else f"{m}m"
    return f"{h:02d}:{m:02d}:{s:02d}"


def build_attendees(info: SessionInfo, campaign: Campaign) -> list[Attendee]:
    attendees = []
    for discord_id, participant in info.participants.items():
        is_dm = campaign.dm.discord_id == discord_id
        known = any(p.discord_id == discord_id for p in campaign.players)
        character = next(
            (p.character for p in campaign.players if p.discord_id == discord_id), None
        )
        attendees.append(
            Attendee(
                discord_id=discord_id,
                player=campaign.player_name(discord_id, participant.display_name),
                character=character,
                label=campaign.speaker_label(discord_id, participant.display_name),
                role="dm" if is_dm else ("player" if known else "guest"),
            )
        )
    # DM first, then players alphabetically: stable, predictable headers.
    attendees.sort(key=lambda a: (a.role != "dm", a.label.lower()))
    return attendees


def merge_lines(lines: list[Line], gap: float = MERGE_GAP_SECONDS) -> list[Line]:
    """Sort by start time and join a speaker's fragments that follow each other closely.

    Only *adjacent* lines are merged, so if someone else spoke in between, the
    interleaving (who interrupted whom) is preserved.
    """
    ordered = sorted(lines, key=lambda ln: (ln.start, ln.discord_id))
    merged: list[Line] = []
    for line in ordered:
        prev = merged[-1] if merged else None
        if prev and prev.discord_id == line.discord_id and line.start - prev.end <= gap:
            prev.text = f"{prev.text} {line.text}".strip()
            prev.end = max(prev.end, line.end)
            if prev.confidence is not None and line.confidence is not None:
                prev.confidence = min(prev.confidence, line.confidence)
        else:
            merged.append(line.model_copy())
    return merged
