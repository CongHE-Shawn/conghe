#!/usr/bin/env python3
"""Today Pulse web server.

Serves the high-tech dashboard and JSON APIs, and keeps the snapshot fresh with
a lightweight scheduler. Pure Python standard library, no pip dependencies.
"""
from __future__ import annotations

import fcntl
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import collector

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "data"
SNAPSHOT_PATH = DATA_DIR / "snapshot.json"
STATUS_PATH = DATA_DIR / "status.json"
WALLPAPER_PATH = DATA_DIR / "wallpaper.jpg"
LOCK_PATH = DATA_DIR / "refresh.lock"
REFRESH_LOG = BASE_DIR / "logs" / "refresh.log"
APP_LOG = BASE_DIR / "logs" / "app.log"

HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8899"))
STARTED_TS = time.time()
_LAUNCH_LOCK = threading.Lock()
_LAST_LAUNCH = 0.0

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
}


def app_log(message: str) -> None:
    try:
        APP_LOG.parent.mkdir(parents=True, exist_ok=True)
        with APP_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except OSError:
        pass


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def snapshot_age_hours(snap: dict[str, Any] | None) -> float | None:
    if not snap:
        return None
    gen = collector.parse_dt(snap.get("generated_at"))
    if not gen:
        return None
    return (collector.now_local() - gen).total_seconds() / 3600


def is_refresh_running() -> bool:
    """Check whether another process holds the refresh lock."""
    try:
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOCK_PATH.open("a") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            return False
    except Exception:
        return False


def launch_refresh(trigger: str = "manual") -> tuple[bool, str]:
    global _LAST_LAUNCH
    with _LAUNCH_LOCK:
        if is_refresh_running():
            return False, "running"
        if time.time() - _LAST_LAUNCH < 4.0:
            return False, "running"
        _LAST_LAUNCH = time.time()
    try:
        REFRESH_LOG.parent.mkdir(parents=True, exist_ok=True)
        logf = REFRESH_LOG.open("a", encoding="utf-8")
        env = dict(os.environ)
        env.setdefault("OLLAMA_MODEL", collector.OLLAMA_MODEL)
        env.setdefault("OLLAMA_URL", collector.OLLAMA_URL)
        subprocess.Popen(
            [sys.executable, str(BASE_DIR / "refresh.py"), "--trigger", trigger, "--quiet"],
            cwd=str(BASE_DIR),
            stdout=logf,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )
        logf.close()
        app_log(f"refresh launched (trigger={trigger})")
        return True, "started"
    except Exception as exc:  # noqa: BLE001
        app_log(f"refresh launch failed: {exc}")
        return False, str(exc)


def freshness_check() -> None:
    """Refresh when the calendar day rolls over or the snapshot gets stale."""
    snap = read_json(SNAPSHOT_PATH)
    now = collector.now_local()
    age = snapshot_age_hours(snap)
    if not snap or age is None:
        # Give a freshly launched subprocess a moment before double-triggering.
        time.sleep(2)
        if not is_refresh_running():
            launch_refresh("boot")
        return
    new_day = snap.get("date") != now.strftime("%Y-%m-%d")
    if new_day and (now.hour >= 5 or now.minute >= 10):
        app_log("new day detected -> refresh")
        launch_refresh("auto-day")
    elif age >= 11 and 6 <= now.hour < 23:
        app_log(f"snapshot stale ({age:.1f}h) -> refresh")
        launch_refresh("auto-stale")


def scheduler_loop() -> None:
    time.sleep(2)
    while True:
        try:
            freshness_check()
        except Exception as exc:  # noqa: BLE001
            app_log(f"scheduler error: {exc}")
        time.sleep(60)


class Handler(BaseHTTPRequestHandler):
    server_version = "TodayPulse/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if self.path.startswith("/api/status") or self.path.startswith("/api/health"):
            return
        sys.stderr.write("[%s] %s - %s\n" % (self.log_date_time_string(), self.address_string(), fmt % args))

    # ---- helpers ---------------------------------------------------------
    def _send_bytes(self, body: bytes, content_type: str, status: int = 200,
                    cache: str = "no-store", extra_headers: dict[str, str] | None = None,
                    head_only: bool = False) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, payload: Any, status: int = 200, head_only: bool = False) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status, cache="no-store", head_only=head_only)

    def _send_file(self, path: Path, cache: str = "no-cache", head_only: bool = False,
                   download_name: str | None = None) -> None:
        if not path.is_file():
            self._send_json({"ok": False, "error": "not_found"}, 404, head_only)
            return
        try:
            body = path.read_bytes()
        except OSError:
            self._send_json({"ok": False, "error": "read_error"}, 500, head_only)
            return
        ctype = MIME.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self._send_bytes(body, ctype, cache=cache, head_only=head_only)

    def _status_payload(self) -> dict[str, Any]:
        status = read_json(STATUS_PATH) or {"state": "idle", "stage": "待机", "progress": 100, "message": "等待首次刷新"}
        snap = read_json(SNAPSHOT_PATH)
        running = is_refresh_running()
        state = status.get("state", "idle")
        if running and state != "running":
            state = "running"
            status["stage"] = "数据采集中"
            status["message"] = "后台正在刷新今日情报…"
        now = collector.now_local()
        age = snapshot_age_hours(snap)
        payload = {
            "ok": True,
            "state": state,
            "running": bool(running or state == "running"),
            "stage": status.get("stage", ""),
            "progress": status.get("progress", 0),
            "message": status.get("message", ""),
            "updated_at": status.get("updated_at"),
            "started_at": status.get("started_at"),
            "finished_at": status.get("finished_at"),
            "snapshot_date": snap.get("date") if snap else None,
            "snapshot_generated_at": snap.get("generated_at") if snap else None,
            "snapshot_age_min": round(age * 60, 1) if age is not None else None,
            "fresh_today": bool(snap and snap.get("date") == now.strftime("%Y-%m-%d")),
            "model": collector.OLLAMA_MODEL,
            "server_time": collector.iso(now),
            "uptime_sec": int(time.time() - STARTED_TS),
        }
        return payload

    # ---- HTTP verbs ------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)

        if path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html", cache="no-cache")
            return
        if path == "/favicon.ico":
            self._send_bytes(b"", "image/x-icon", status=204, cache="public, max-age=86400")
            return
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            candidate = (STATIC_DIR / rel).resolve()
            try:
                candidate.relative_to(STATIC_DIR.resolve())
            except ValueError:
                self._send_json({"ok": False, "error": "forbidden"}, 403)
                return
            cache = "public, max-age=600" if parsed.query else "no-cache"
            self._send_file(candidate, cache=cache)
            return
        if path == "/api/dashboard":
            snap = read_json(SNAPSHOT_PATH)
            if not snap:
                self._send_json({"ok": False, "error": "warming_up", "message": "首份快照正在生成…"}, 503)
                return
            self._send_json(snap)
            return
        if path == "/api/status":
            self._send_json(self._status_payload())
            return
        if path == "/api/health":
            status = self._status_payload()
            self._send_json({"ok": True, "service": "today-pulse", "time": status["server_time"],
                             "snapshot_date": status["snapshot_date"], "running": status["running"]})
            return
        if path == "/api/wallpaper":
            if WALLPAPER_PATH.is_file():
                self._send_file(WALLPAPER_PATH, cache="public, max-age=1800")
            else:
                self._send_json({"ok": False, "error": "no_wallpaper"}, 404)
            return
        if path == "/robots.txt":
            self._send_bytes(b"User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8", cache="public, max-age=86400")
            return
        self._send_json({"ok": False, "error": "not_found"}, 404)

    def do_HEAD(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        if path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html", head_only=True)
        elif path == "/api/health":
            body = json.dumps({"ok": True}).encode()
            self._send_bytes(body, "application/json", head_only=True)
        else:
            self._send_json({"ok": False}, 404, head_only=True)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        # Drain any small request body so keep-alive stays healthy.
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(min(length, 1024 * 64))
        except Exception:
            pass

        if path == "/api/refresh":
            ok, message = launch_refresh("manual")
            if ok:
                self._send_json({"ok": True, "started": True, "message": "数据雷达已启动"}, 202)
            else:
                self._send_json({"ok": False, "started": False, "error": message, "message": "已有刷新任务在运行"},
                                409 if message == "running" else 500)
            return
        self._send_json({"ok": False, "error": "not_found"}, 404)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    APP_LOG.parent.mkdir(parents=True, exist_ok=True)
    app_log(f"starting Today Pulse on {HOST}:{PORT} (pid={os.getpid()})")
    threading.Thread(target=scheduler_loop, name="today-pulse-scheduler", daemon=True).start()
    server = Server((HOST, PORT), Handler)
    print(f"Today Pulse listening on http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app_log("server stopped")


if __name__ == "__main__":
    main()