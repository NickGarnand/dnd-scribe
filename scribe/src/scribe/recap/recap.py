"""Write the session recap with Claude, hierarchically for long sessions.

Map/reduce:
1. Split the transcript into chunks of about RECAP_CHUNK_CHARS at line boundaries.
2. (map)    If there's more than one chunk, Claude takes structured notes on each.
            Notes are cached on disk per chunk, so a failure mid-way resumes.
3. (reduce) Claude turns the notes (or a short session's whole transcript) into the
            final structured recap, including campaign-memory updates.
4. Our code renders the Markdown, adds the header, and updates campaign memory.

Why hierarchical: summarising 4 hours in one go tends to over-weight the start
and end of a session. Per-part notes keep the middle sharp, and keep each call
small enough to retry cheaply.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable

from scribe.campaigns import Campaign
from scribe.config import Settings
from scribe.jsonio import read_json, write_json_atomic, write_text_atomic
from scribe.recap import prompts
from scribe.recap.llm import ClaudeLLM, StructuredLLM
from scribe.recap.memory import CampaignMemory
from scribe.recap.models import ChunkNotes, Recap
from scribe.sessions import Session, Stage
from scribe.transcript import Transcript, format_clock

log = logging.getLogger(__name__)

LLMFactory = Callable[[Settings], StructuredLLM]


def chunk_lines(text: str, max_chars: int) -> list[str]:
    """Split on line boundaries into chunks of at most ~max_chars (a single huge line stays whole)."""
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.splitlines():
        if current and size + len(line) + 1 > max_chars:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


def _attendees_text(transcript: Transcript) -> str:
    return "\n".join(
        f"- {a.player}: Dungeon Master" if a.role == "dm" else f"- {a.player} plays {a.label}"
        for a in transcript.attendees
    )


def write_recap(
    session: Session,
    transcript: Transcript,
    campaign: Campaign,
    settings: Settings,
    *,
    force: bool = False,
    llm_factory: LLMFactory = ClaudeLLM,
) -> Recap | None:
    recap_json = session.output("recap.json")
    if recap_json.exists() and not force:
        log.info("Recap already exists for %s; skipping (use --redo-recap to rewrite)", session.id)
        return None
    if not transcript.lines:
        log.warning("Transcript is empty; no recap written")
        return None

    llm = llm_factory(settings)
    memory = CampaignMemory.load(settings.memory_dir, campaign.slug)
    context = prompts.context_block(
        campaign.name,
        _attendees_text(transcript),
        campaign.vocabulary,
        memory.to_prompt_text(before_session=transcript.session_number),
    )

    chunks = chunk_lines(transcript.to_prompt_text(), settings.recap_chunk_chars)
    if len(chunks) == 1:
        session.set_status(Stage.RECAPPING, 0.2, "Claude is writing the recap")
        body = f"<transcript>\n{chunks[0]}\n</transcript>"
        from_notes = False
    else:
        notes = _chunk_notes(session, llm, context, chunks, settings.recap_model)
        body = "\n\n".join(
            f'<notes part="{i + 1}">\n{n.model_dump_json(indent=1)}\n</notes>'
            for i, n in enumerate(notes)
        )
        from_notes = True
        session.set_status(Stage.RECAPPING, 0.85, "Claude is combining the notes into the recap")

    recap = llm.structured(
        system=prompts.SYSTEM,
        prompt=prompts.recap_prompt(context, body, from_notes),
        schema=Recap,
        effort="high",
    )

    write_json_atomic(recap_json, recap.model_dump(mode="json"))
    write_text_atomic(session.output("recap.md"), render_markdown(recap, transcript))

    if transcript.session_number is not None:
        memory.apply(
            recap.memory_updates,
            session=transcript.session_number,
            date=transcript.started_at.date().isoformat(),
            title=recap.title,
        )
        memory.save(settings.memory_dir)
    log.info("Recap written for %s: %s", session.id, recap.title)
    return recap


def _chunk_notes(
    session: Session, llm: StructuredLLM, context: str, chunks: list[str], model: str
) -> list[ChunkNotes]:
    """Map step, with a per-chunk cache keyed by content so reruns skip finished parts."""
    cache_dir = session.root / "recap_parts"
    notes: list[ChunkNotes] = []
    for i, chunk in enumerate(chunks):
        digest = hashlib.sha256(f"{model}\n{context}\n{chunk}".encode()).hexdigest()[:16]
        path = cache_dir / f"part-{i + 1:02d}-{digest}.json"
        cached = read_json(path)
        if cached is not None:
            notes.append(ChunkNotes.model_validate(cached))
            continue
        session.set_status(
            Stage.RECAPPING,
            0.8 * i / len(chunks),
            f"Claude is taking notes on part {i + 1} of {len(chunks)}",
        )
        part = llm.structured(
            system=prompts.SYSTEM,
            prompt=prompts.chunk_prompt(context, i + 1, len(chunks), chunk),
            schema=ChunkNotes,
            effort="medium",
        )
        write_json_atomic(path, part.model_dump(mode="json"))
        notes.append(part)
    return notes


# --- Markdown ------------------------------------------------------------------
def _bullets(items: list[str], empty: str = "_Nothing this session._") -> list[str]:
    return [f"- {i}" for i in items] if items else [empty]


def render_markdown(recap: Recap, transcript: Transcript) -> str:
    t = transcript
    date = t.started_at.astimezone().strftime("%A, %B %d, %Y")
    out: list[str] = [
        f"# {t.campaign_name}, Session {t.session_number or '?'}: {recap.title}",
        "",
        # 1. Session header
        "## Session info",
        "",
        f"- **Campaign:** {t.campaign_name}",
        f"- **Session:** {t.session_number or '?'}",
        f"- **Date:** {date} ({format_clock(t.duration_seconds, short=True)})",
        "- **At the table:**",
    ]
    for a in t.attendees:
        # 4-space indent: nested lists render the same in GitHub, Obsidian and Python-Markdown.
        if a.role == "dm":
            out.append(f"    - {a.player} → **DM**")
        elif a.role == "guest":
            out.append(f"    - {a.player} (guest, not in the campaign file)")
        else:
            out.append(f"    - {a.player} → **{a.label}**")
    out += ["", f"> {recap.tldr}", ""]

    # 2. Play-by-play
    out += ["## Play-by-play", ""]
    for scene in recap.play_by_play:
        out += [f"### {scene.title} `{scene.start}`", ""]
        for b in scene.beats:
            who = f" _({', '.join(b.characters)})_" if b.characters else ""
            out.append(f"- `{b.time}` {b.summary}{who}")
        out.append("")

    # 3. Key moments
    km = recap.key_moments
    out += ["## Key moments", "", "**Combat**", "", *_bullets(km.combat), ""]
    out += ["**Major decisions**", "", *_bullets(km.decisions), ""]
    out += ["**Loot and XP**", "", *_bullets(km.loot_and_xp), ""]

    # 4. NPCs and places
    out += ["## NPCs met", ""]
    out += [f"- **{n.name}** ({n.disposition}): {n.description}" for n in recap.npcs_met] or [
        "_None._"
    ]
    out += ["", "## Places visited", ""]
    out += [f"- **{p.name}**: {p.description}" for p in recap.places_visited] or ["_None._"]

    # 5. Open threads
    out += ["", "## Open threads and follow-ups", ""]
    order = {"high": 0, "medium": 1, "low": 2}
    for th in sorted(recap.open_threads, key=lambda x: order[x.priority]):
        out.append(f"- [ ] **{th.kind.title()}** ({th.priority}): {th.thread}")
    if not recap.open_threads:
        out.append("_None._")

    # 6. Takeaways
    out += ["", "## Takeaways", "", *_bullets(recap.takeaways)]

    # 7. DM notes
    dm = recap.dm_notes
    out += ["", "## DM notes", "", f"**Pacing:** {dm.pacing}", "", "**Player engagement**", ""]
    out += [f"- **{p.character}:** {p.note}" for p in dm.player_engagement] or ["_No notes._"]
    out += ["", "**Unresolved rulings**", "", *_bullets(dm.unresolved_rulings, "_None._")]
    out += ["", "**Prep ideas for next session**", "", *_bullets(dm.prep_ideas, "_None._")]

    # 8. Memorable quotes
    out += ["", "## Memorable quotes", ""]
    for q in recap.memorable_quotes:
        out += [f"> “{q.text}”", f"> — **{q.speaker}** `{q.time}`: {q.context}", ""]
    if not recap.memorable_quotes:
        out.append("_None._")

    out += [
        "",
        "---",
        f"_Recap written by Claude from an automatic transcript ({t.engine}). "
        "Names and details may contain mistakes._",
    ]
    return "\n".join(out) + "\n"


def recap_summary_for_ui(recap_path) -> dict | None:
    """Small summary (title + tl;dr) for session lists."""
    try:
        data = json.loads(recap_path.read_text(encoding="utf-8"))
        return {"title": data.get("title"), "tldr": data.get("tldr")}
    except (OSError, ValueError):
        return None
