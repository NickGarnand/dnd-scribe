"""Command-line entry point: ``scribe <command>``.

Commands:
  doctor              Check the setup and explain anything that's missing.
  campaigns           List configured campaigns.
  process <session>   Transcribe (and recap) one session; resumes if interrupted.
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
