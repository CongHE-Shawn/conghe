#!/usr/bin/env python3
"""CLI entry point for refreshing the Today Pulse snapshot.

Uses a non-blocking file lock so the web UI, the systemd timer and manual runs
never trample each other.
"""
from __future__ import annotations

import argparse
import fcntl
import sys
import traceback
from datetime import datetime
from pathlib import Path

import collector

BASE_DIR = Path(__file__).resolve().parent
LOCK_PATH = BASE_DIR / "data" / "refresh.lock"


def is_fresh(max_age_hours: float) -> bool:
    try:
        import json
        snap = json.loads(collector.SNAPSHOT_PATH.read_text(encoding="utf-8"))
        generated = collector.parse_dt(snap.get("generated_at"))
        now = collector.now_local()
        if not generated or snap.get("date") != now.strftime("%Y-%m-%d"):
            return False
        age_hours = (now - generated).total_seconds() / 3600
        return age_hours < max_age_hours
    except Exception:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh Today Pulse snapshot")
    parser.add_argument("--trigger", default="cli", help="manual / timer / boot / cli")
    parser.add_argument("--if-stale", type=float, default=None, metavar="HOURS",
                        help="Skip when today's snapshot is younger than HOURS")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock_fh = LOCK_PATH.open("w")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        collector.log(f"refresh skipped ({args.trigger}): another refresh is already running")
        return 0

    try:
        if args.if_stale is not None and is_fresh(args.if_stale):
            collector.log(f"refresh skipped ({args.trigger}): snapshot is still fresh (< {args.if_stale}h)")
            return 0
        collector.build_snapshot(
            trigger=args.trigger,
            progress_cb=None if args.quiet else (lambda pct, stage: print(f"[{pct:3d}%] {stage}", flush=True)),
        )
        return 0
    except Exception as exc:  # noqa: BLE001
        tb = traceback.format_exc()
        collector.log(f"refresh FAILED ({args.trigger}): {exc}\n{tb}")
        collector.write_status(
            "error", "刷新失败", 0, f"刷新失败：{type(exc).__name__}: {str(exc)[:160]}",
            trigger=args.trigger, finished_at=collector.iso(collector.now_local()),
        )
        return 1
    finally:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        lock_fh.close()


if __name__ == "__main__":
    sys.exit(main())