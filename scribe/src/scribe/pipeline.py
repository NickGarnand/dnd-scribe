"""Turn a recorded session into a transcript (and, in later stages, a recap).

The pipeline is resumable at every step:
- Transcription results are saved per utterance in ``transcribe_manifest.json``.
  If the PC crashes or the DM closes the app at hour 3 of a 4-hour session,
  running it again only transcribes what's left.
- Each later stage writes its own output file and is skipped when that file
  already exists (unless forced).
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from scribe.audio import duration_seconds, load_audio
from scribe.campaigns import Campaign, CampaignStore
from scribe.config import Settings, get_settings
from scribe.errors import ConfigError, ScribeError, TranscriptionError
from scribe.jsonio import read_json, write_json_atomic
from scribe.recap.llm import ClaudeLLM
from scribe.recap.recap import LLMFactory, write_recap
from scribe.sessions import Session, SessionInfo, SessionStore, Stage
from scribe.storage import publish_session
from scribe.transcript import Line, Transcript, build_attendees, merge_lines
from scribe.transcription import EngineResult, TranscriptionEngine, create_engine

log = logging.getLogger(__name__)

# Clips shorter than this can't contain a word; skip them without loading a model.
MIN_CLIP_SECONDS = 0.25

EngineFactory = Callable[[Settings], TranscriptionEngine]


# --- locking -------------------------------------------------------------------
def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # exists, owned by someone else
        return True
    except OSError:
        return False
    return True


@contextmanager
def session_lock(session: Session):
    """Stop two processes (e.g. the web app and a CLI run) processing one session at once."""
    lock = session.root / ".processing.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            pid = int(lock.read_text().strip() or 0)
        except (OSError, ValueError):
            pid = 0
        if pid and _pid_alive(pid) and pid != os.getpid():
            raise ScribeError(
                f"Session {session.id} is already being processed.",
                "Wait for it to finish; progress is shown in the web UI.",
            ) from None
        lock.unlink(missing_ok=True)  # stale lock from a crash
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield
    finally:
        lock.unlink(missing_ok=True)


# --- transcription -------------------------------------------------------------
def _manifest_key(discord_id: str, path: Path) -> str:
    return f"{discord_id}/{path.name}"


def transcribe_session(
    session: Session,
    info: SessionInfo,
    campaign: Campaign,
    settings: Settings,
    engine_factory: EngineFactory = create_engine,
) -> Transcript:
    utterances = session.utterance_files()
    if not utterances:
        raise TranscriptionError(
            "This session has no recorded audio.",
            "Nobody who opted in spoke while the bot was recording. Check /scribe status "
            "next time to see who is being recorded.",
        )

    manifest = read_json(session.manifest_path, default=None) or {}
    engine: TranscriptionEngine | None = None
    results: dict[str, dict] = manifest.get("results", {})
    todo = [u for u in utterances if _manifest_key(u[0], u[2]) not in results]
    total = len(utterances)
    log.info("Session %s: %d utterances, %d left to transcribe", session.id, total, len(todo))

    if todo:
        engine = engine_factory(settings)
        if manifest.get("engine") and manifest["engine"] != engine.id:
            # Mixing engines inside one transcript would be confusing; start over.
            log.warning(
                "Engine changed from %s to %s; re-transcribing", manifest["engine"], engine.id
            )
            results = {}
            todo = list(utterances)
        manifest = {"engine": engine.id, "results": results}

    done_since_save = 0
    started = time.monotonic()

    def save() -> None:
        write_json_atomic(session.manifest_path, manifest)

    for i in range(0, len(todo), engine.batch_size if engine else 1):
        assert engine is not None
        batch = todo[i : i + engine.batch_size]
        clips, keys = [], []
        for discord_id, offset, path in batch:
            key = _manifest_key(discord_id, path)
            try:
                audio = load_audio(path)
            except TranscriptionError as exc:
                log.warning("%s", exc.problem)
                results[key] = {"error": exc.problem, "discord_id": discord_id, "offset_ms": offset}
                continue
            seconds = duration_seconds(audio)
            if seconds < MIN_CLIP_SECONDS:
                results[key] = {"text": "", "discord_id": discord_id, "offset_ms": offset}
                continue
            clips.append(audio)
            keys.append((key, discord_id, offset, seconds))

        for (key, discord_id, offset, seconds), result in zip(
            keys, _transcribe_batch(engine, clips, campaign), strict=True
        ):
            results[key] = {
                **(result.to_dict() if result else {"text": "", "error": "engine failed"}),
                "discord_id": discord_id,
                "offset_ms": offset,
                "duration": seconds,
            }

        done_since_save += len(batch)
        if done_since_save >= settings.checkpoint_every:
            save()
            done_since_save = 0
        done = total - len(todo) + i + len(batch)
        elapsed = time.monotonic() - started
        rate = (i + len(batch)) / elapsed if elapsed > 0 else 0
        eta = (len(todo) - i - len(batch)) / rate if rate else 0
        session.set_status(
            Stage.TRANSCRIBING,
            done / total,
            f"Transcribed {done} of {total} lines"
            + (f", about {eta / 60:.0f} min left" if eta > 60 else ""),
        )
    if engine is not None:
        save()

    return _assemble(info, campaign, manifest.get("engine", "unknown"), results)


def _transcribe_batch(
    engine: TranscriptionEngine, clips: list, campaign: Campaign
) -> list[EngineResult | None]:
    """Transcribe a batch; if the batch fails, retry clip by clip so one bad clip can't sink it."""
    if not clips:
        return []
    kwargs = {"language": campaign.language, "vocabulary": campaign.vocabulary}
    try:
        return list(engine.transcribe(clips, **kwargs))
    except Exception as exc:
        log.warning("Batch of %d failed (%s); retrying one at a time", len(clips), exc)
    out: list[EngineResult | None] = []
    for clip in clips:
        try:
            out.append(engine.transcribe([clip], **kwargs)[0])
        except Exception as exc:
            log.error("Clip failed to transcribe: %s", exc)
            out.append(None)
    return out


def _assemble(
    info: SessionInfo, campaign: Campaign, engine_id: str, results: dict[str, dict]
) -> Transcript:
    lines: list[Line] = []
    errors = 0
    for entry in results.values():
        if entry.get("error"):
            errors += 1
        text = (entry.get("text") or "").strip()
        if not text:
            continue
        base = entry["offset_ms"] / 1000
        words = entry.get("words") or []
        start = base + (words[0]["start"] if words else 0.0)
        end = base + (words[-1]["end"] if words else entry.get("duration", 0.0))
        discord_id = entry["discord_id"]
        participant = info.participants.get(discord_id)
        lines.append(
            Line(
                start=round(start, 2),
                end=round(max(end, start), 2),
                speaker=campaign.speaker_label(
                    discord_id, participant.display_name if participant else None
                ),
                discord_id=discord_id,
                text=text,
                confidence=entry.get("confidence"),
            )
        )
    if errors:
        log.warning("%d utterances could not be transcribed and were skipped", errors)
    return Transcript(
        session_id=info.id,
        campaign_slug=campaign.slug,
        campaign_name=campaign.name,
        session_number=info.session_number,
        started_at=info.started_at,
        ended_at=info.ended_at,
        engine=engine_id,
        attendees=build_attendees(info, campaign),
        lines=merge_lines(lines),
        interrupted=info.interrupted,
    )


# --- orchestration -------------------------------------------------------------
def _load_campaign(settings: Settings, slug: str) -> Campaign:
    try:
        return CampaignStore(settings.campaigns_dir).get(slug)
    except ConfigError:
        # The campaign file was deleted or renamed. Still produce a transcript,
        # just with Discord names instead of character names.
        log.warning("Campaign '%s' not found; using Discord names", slug)
        return Campaign(slug=slug, name=slug.replace("-", " ").title())


def process_session(
    session_id: str,
    *,
    settings: Settings | None = None,
    engine_factory: EngineFactory = create_engine,
    llm_factory: LLMFactory | None = None,
    force_recap: bool = False,
) -> Transcript:
    """Run every stage for one session. Safe to call again after a failure."""
    settings = settings or get_settings()
    store = SessionStore(settings.sessions_dir)
    session = store.get(session_id)
    with session_lock(session):
        try:
            info = session.load_info()
            if info.state.value == "recording":
                raise ScribeError(
                    "This session is still being recorded.", "Stop it with /scribe stop first."
                )
            campaign = _load_campaign(settings, info.campaign)
            if info.session_number is None:
                info.session_number = store.next_session_number(info.campaign, info.started_at)
                session.save_info(info)

            session.set_status(Stage.TRANSCRIBING, 0.0, "Starting transcription")
            transcript = transcribe_session(session, info, campaign, settings, engine_factory)
            transcript.save(session.root)
            log.info("Transcript saved: %d lines", len(transcript.lines))

            session.set_status(Stage.RECAPPING, 0.0, "Preparing the recap")
            write_recap(
                session,
                transcript,
                campaign,
                settings,
                force=force_recap,
                llm_factory=llm_factory or ClaudeLLM,
            )

            session.set_status(Stage.UPLOADING, 0.5, "Saving to your library and Google Drive")
            outputs = publish_session(session, transcript, settings)
            for key, value in outputs.items():
                session.add_output(key, value)

            session.set_status(Stage.DONE, 1.0, "Finished")
            return transcript
        except ScribeError as exc:
            log.error("Processing %s failed: %s", session_id, exc.friendly())
            session.fail(exc)
            raise
        except Exception as exc:
            log.exception("Unexpected error while processing %s", session_id)
            err = ScribeError(
                f"Something unexpected went wrong: {exc}",
                "Try 'Process again'. Finished work is kept. If it keeps failing, send the "
                "file data/logs/scribe.log with a bug report.",
            )
            session.fail(err)
            raise err from exc
