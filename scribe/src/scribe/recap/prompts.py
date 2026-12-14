"""Prompt text for the recap. Kept separate so it's easy to read and tune."""

from __future__ import annotations

SYSTEM = """\
You are the scribe for a tabletop role-playing group (usually D&D). You turn an
automatic transcript of a game session into notes the Dungeon Master and players
will actually read.

About the transcript:
- It comes from speech recognition, one track per person, merged by time. Each
  line is "[hh:mm:ss] Speaker: text". "DM" is the Dungeon Master, who also voices
  every NPC and narrates. Other speakers are labelled with their character's name.
- Expect recognition mistakes, especially fantasy names. Use the campaign
  vocabulary and campaign memory to spell names correctly, and record each fix
  you make.
- People talk over each other and the table mixes in-character play with
  out-of-character chat (rules, snacks, jokes, scheduling). The story sections
  are about in-character events; out-of-character observations useful to the DM
  belong in the DM/table notes.

Rules:
- Be accurate. Only include what the transcript supports. If something is
  unclear, say so briefly rather than guessing.
- Write in past tense, third person, using character names (not player names).
- Keep timestamps from the transcript so the DM can find moments again.
- Be concise and concrete. Prefer specific names, numbers and items over vague summaries.
- DM notes should be practical and kind: they help the DM run a better next session.
- Write in the same language the session was played in.
"""


def context_block(
    campaign_name: str, attendees: str, vocabulary: list[str], memory_text: str
) -> str:
    vocab = ", ".join(vocabulary) if vocabulary else "(none provided)"
    return (
        f"<campaign>{campaign_name}</campaign>\n"
        f"<at_the_table>\n{attendees}\n</at_the_table>\n"
        f"<vocabulary>{vocab}</vocabulary>\n"
        f"<campaign_memory>\n{memory_text}\n</campaign_memory>\n"
    )


def chunk_prompt(context: str, part: int, parts: int, transcript_text: str) -> str:
    return (
        f"{context}\n"
        f"This is part {part} of {parts} of the session transcript. Take detailed notes "
        "on this part only; another step will combine all parts.\n\n"
        f'<transcript part="{part}">\n{transcript_text}\n</transcript>'
    )


def recap_prompt(context: str, notes_or_transcript: str, from_notes: bool) -> str:
    what = (
        "Below are detailed notes on each part of the session, in order. Combine them "
        "into the final recap; merge duplicates across parts."
        if from_notes
        else "Below is the full session transcript."
    )
    return (
        f"{context}\n{what} Write the complete session recap. Also fill in "
        "memory_updates: only NPCs, places and quests that appeared or changed this "
        "session, using the spellings from the campaign memory where they match.\n\n"
        f"{notes_or_transcript}"
    )
