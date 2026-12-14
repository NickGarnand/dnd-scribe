"""Errors that are safe to show to a non-technical DM.

Every error raised on purpose by Scribe is a ``ScribeError``. It carries two
pieces of plain-English text: what went wrong, and how to fix it. The web UI and
the CLI show both, so a DM never has to read a stack trace to get unstuck.
"""

from __future__ import annotations


class ScribeError(Exception):
    """An expected failure with a friendly explanation and a suggested fix."""

    def __init__(self, problem: str, fix: str | None = None) -> None:
        super().__init__(problem)
        self.problem = problem
        self.fix = fix

    def friendly(self) -> str:
        """Return the message as one or two lines for logs, the CLI and the UI."""
        return f"{self.problem}\nHow to fix it: {self.fix}" if self.fix else self.problem

    def to_dict(self) -> dict[str, str | None]:
        return {"problem": self.problem, "fix": self.fix}


class ConfigError(ScribeError):
    """Missing or invalid settings (.env or a campaign file)."""


class TranscriptionError(ScribeError):
    """The speech-to-text engine failed or is not installed."""


class RecapError(ScribeError):
    """Claude could not produce the recap (bad key, rate limit, network...)."""


class StorageError(ScribeError):
    """Saving to disk or Google Drive failed."""
