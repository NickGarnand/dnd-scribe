"""Command-line entry point: ``scribe <command>``.

Commands:
  doctor              Check the setup and explain anything that's missing.
  campaigns           List configured campaigns.
  process <session>   Transcribe (and recap) one session; resumes if interrupted.
  serve               Start the web UI (and the processing worker).
  drive-login         Sign in to Google Drive (only for DRIVE_MODE=api).
"""

from __future__ import annotations

import argparse
import logging
import sys

from scribe import __version__
from scribe.config import get_settings
from scribe.errors import ScribeError
from scribe.logging_setup import setup_logging

log = logging.getLogger("scribe")


def _cmd_doctor(_: argparse.Namespace) -> int:
    from scribe.doctor import run_checks

    ok = True
    for check in run_checks(get_settings()):
        icon = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}[check.level]
        print(f"[{icon}] {check.name}: {check.message}")
        if check.fix:
            print(f"        How to fix it: {check.fix}")
        ok = ok and check.level != "fail"
    print(
        "\nEverything needed is in place."
        if ok
        else "\nFix the FAIL items above, then run this again."
    )
    return 0 if ok else 1


def _cmd_campaigns(_: argparse.Namespace) -> int:
    from scribe.campaigns import CampaignStore

    campaigns = CampaignStore(get_settings().campaigns_dir).list()
    if not campaigns:
        print("No campaigns yet. Create one in the web UI or copy config/campaigns/_example.yaml.")
    for c in campaigns:
        print(f"{c.slug:30} {c.name}  ({len(c.players)} players)")
    return 0


def _cmd_process(args: argparse.Namespace) -> int:
    from scribe.pipeline import process_session

    transcript = process_session(args.session_id, force_recap=args.redo_recap)
    print(f"Done: {len(transcript.lines)} lines. Files are in data/sessions/{args.session_id}/")
    return 0


def _cmd_drive_login(args: argparse.Namespace) -> int:
    from scribe.storage.drive_api import login

    path = login(get_settings(), port=args.port, open_browser=not args.no_browser)
    print(f"Signed in to Google Drive. Token saved to {path} (keep it private).")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    settings = get_settings()
    host = args.host or settings.web_host
    port = args.port or settings.web_port
    print(f"Scribe is running. Open http://localhost:{port} in your browser.")
    uvicorn.run(
        "scribe.web.app:create_app",
        factory=True,
        host=host,
        port=port,
        log_level="warning",  # our own logging covers requests that matter
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scribe", description="DND Session Scribe")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check the setup").set_defaults(func=_cmd_doctor)
    sub.add_parser("campaigns", help="list campaigns").set_defaults(func=_cmd_campaigns)

    p = sub.add_parser("process", help="transcribe (and recap) a recorded session")
    p.add_argument("session_id")
    p.add_argument("--redo-recap", action="store_true", help="rewrite the recap even if one exists")
    p.set_defaults(func=_cmd_process)

    s = sub.add_parser("serve", help="start the web UI and the processing worker")
    s.add_argument("--host")
    s.add_argument("--port", type=int)
    s.set_defaults(func=_cmd_serve)

    d = sub.add_parser("drive-login", help="sign in to Google Drive (DRIVE_MODE=api)")
    d.add_argument("--port", type=int, default=8090)
    d.add_argument("--no-browser", action="store_true", help="print the sign-in link instead")
    d.set_defaults(func=_cmd_drive_login)

    args = parser.parse_args(argv)
    try:
        settings = get_settings()
        setup_logging(settings.log_level, settings.data_dir / "logs")
        settings.ensure_dirs()
        return args.func(args)
    except ScribeError as exc:
        # Expected problems: print the friendly version, no stack trace.
        print(f"\n{exc.friendly()}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(
            "\nStopped. Run the same command again to pick up where it left off.", file=sys.stderr
        )
        return 130


if __name__ == "__main__":
    sys.exit(main())
