"""Logging: readable console output plus a rotating file the DM can attach to a bug report."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(level: str = "INFO", log_dir: Path | None = None) -> None:
    root = logging.getLogger()
    if getattr(root, "_scribe_configured", False):
        return
    root.setLevel(level.upper())

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(_FORMAT, datefmt="%H:%M:%S"))
    root.addHandler(console)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        # 5 x 2 MB keeps a few sessions' worth of history without filling the disk.
        file_handler = logging.handlers.RotatingFileHandler(
            log_dir / "scribe.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(file_handler)

    # Third-party libraries are chatty at INFO; keep the log focused on Scribe.
    for noisy in ("httpx", "httpcore", "googleapiclient", "urllib3", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._scribe_configured = True  # type: ignore[attr-defined]
