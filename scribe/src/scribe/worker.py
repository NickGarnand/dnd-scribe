"""Background worker that processes sessions one at a time.

Transcription uses all CPU cores, so running two sessions in parallel would only
make both slower. A single thread with a queue keeps the web UI responsive and
processing predictable.
"""

from __future__ import annotations

import logging
import queue
import threading

from scribe.config import Settings
from scribe.errors import ScribeError
from scribe.sessions import RecordingState, SessionStore, Stage

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, settings: Settings, process=None) -> None:
        from scribe.pipeline import process_session

        self.settings = settings
        self._process = process or process_session
        self._queue: queue.Queue[tuple[str, bool]] = queue.Queue()
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self.current: str | None = None
        self._thread = threading.Thread(target=self._run, name="scribe-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def enqueue(self, session_id: str, redo_recap: bool = False) -> bool:
        """Queue a session. Returns False if it is already queued or running."""
        with self._lock:
            if session_id in self._pending:
                return False
            self._pending.add(session_id)
        store = SessionStore(self.settings.sessions_dir)
        store.get(session_id).set_status(Stage.WAITING, 0.0, "Queued")
        self._queue.put((session_id, redo_recap))
        return True

    def is_busy(self, session_id: str) -> bool:
        with self._lock:
            return session_id in self._pending

    def enqueue_unprocessed(self) -> list[str]:
        """On startup: pick up sessions that were recorded but never processed,
        and ones interrupted mid-processing (e.g. the PC was shut down)."""
        queued = []
        for session, info in SessionStore(self.settings.sessions_dir).list():
            if info.state != RecordingState.RECORDED:
                continue
            status = session.load_status()
            never_started = not session.status_path.exists()
            interrupted = status.stage in (Stage.TRANSCRIBING, Stage.RECAPPING, Stage.UPLOADING)
            if (never_started or interrupted or status.stage == Stage.WAITING) and self.enqueue(
                session.id
            ):
                queued.append(session.id)
        if queued:
            log.info("Resuming processing for: %s", ", ".join(queued))
        return queued

    def _run(self) -> None:
        while True:
            session_id, redo = self._queue.get()
            self.current = session_id
            try:
                self._process(session_id, force_recap=redo)
            except ScribeError:
                pass  # already logged and written to status.json for the UI
            except BaseException:  # never let the worker thread die
                log.exception("Worker crashed while processing %s", session_id)
            finally:
                self.current = None
                with self._lock:
                    self._pending.discard(session_id)
                self._queue.task_done()

    def join(self) -> None:
        """Wait until the queue is empty (used by tests)."""
        self._queue.join()
