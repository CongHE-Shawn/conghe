#!/usr/bin/env python3
"""今日脉冲 integration for 琮盉: embed the existing panel under /pulse."""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import db
import webui

PULSE_DIR = webui.PULSE_DIR
PULSE_STATIC = PULSE_DIR / "static"
PULSE_DATA = PULSE_DIR / "data"
SNAPSHOT_PATH = PULSE_DATA / "snapshot.json"
STATUS_PATH = PULSE_DATA / "status.json"
WALLPAPER_PATH = PULSE_DATA / "wallpaper.jpg"
LOCK_PATH = PULSE_DATA / "refresh.lock"
REFRESH_LOG = PULSE_DIR / "logs" / "refresh.log"
STARTED_TS = time.time()
_LAUNCH_LOCK = threading.Lock()
_LAST_LAUNCH = 0.0
PULSE_MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8",
              ".json": "application/json; charset=utf-8", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
              ".svg": "image/svg+xml", ".webp": "image/webp", ".ico": "image/x-icon"}


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _iso_now() -> str:
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def _parse_dt(value):
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone(timedelta(hours=8)))
        return d
    except Exception:
        return None


def _pulse_is_running() -> bool:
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


def _pulse_launch_refresh(trigger: str = "manual") -> tuple[bool, str]:
    global _LAST_LAUNCH
    with _LAUNCH_LOCK:
        if _pulse_is_running():
            return False, "running"
        if time.time() - _LAST_LAUNCH < 4.0:
            return False, "running"
        _LAST_LAUNCH = time.time()
    try:
        REFRESH_LOG.parent.mkdir(parents=True, exist_ok=True)
        logf = REFRESH_LOG.open("a", encoding="utf-8")
        env = dict(os.environ)
        env.setdefault("OLLAMA_MODEL", db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b"))
        env.setdefault("OLLAMA_URL", db.CONFIG.get("ollama_url", "http://127.0.0.1:11434"))
        subprocess.Popen(
            [sys.executable, str(PULSE_DIR / "refresh.py"), "--trigger", trigger, "--quiet"],
            cwd=str(PULSE_DIR), stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True, env=env,
        )
        logf.close()
        return True, "started"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _pulse_status_payload() -> dict:
    status = _read_json(STATUS_PATH) or {"state": "idle", "stage": "待机", "progress": 100, "message": "等待首次刷新"}
    snap = _read_json(SNAPSHOT_PATH)
    running = _pulse_is_running()
    state = status.get("state", "idle")
    if running and state != "running":
        state = "running"
        status["stage"] = "数据采集中"
        status["message"] = "后台正在刷新今日情报…"
    now = datetime.now(timezone(timedelta(hours=8)))
    gen = _parse_dt(snap.get("generated_at")) if snap else None
    age_h = (now - gen.astimezone(timezone(timedelta(hours=8)))).total_seconds() / 3600 if gen else None
    return {
        "ok": True, "state": state, "running": bool(running or state == "running"),
        "stage": status.get("stage", ""), "progress": status.get("progress", 0), "message": status.get("message", ""),
        "updated_at": status.get("updated_at"), "started_at": status.get("started_at"), "finished_at": status.get("finished_at"),
        "snapshot_date": snap.get("date") if snap else None,
        "snapshot_generated_at": snap.get("generated_at") if snap else None,
        "snapshot_age_min": round(age_h * 60, 1) if age_h is not None else None,
        "fresh_today": bool(snap and snap.get("date") == now.strftime("%Y-%m-%d")),
        "model": db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b"),
        "server_time": now.isoformat(timespec="seconds"),
        "uptime_sec": int(time.time() - STARTED_TS),
    }


class PulseRoutes:
    def _get_pulse(self):
        index = PULSE_STATIC / "index.html"
        if not index.is_file():
            return self._error(500, "今日脉冲尚未安装", "没有找到 today-pulse/static/index.html，请确认今日脉冲模块存在。")
        html = index.read_text(encoding="utf-8")
        html = html.replace('href="/static/style.css?v=2"', 'href="/pulse/static/style.css?v=2"')
        html = html.replace('src="/static/app.js?v=2"', 'src="/pulse/static/app.js?v=2"')
        html = html.replace('href="/" aria-label="今日脉冲首页"', 'href="/pulse" aria-label="今日脉冲首页"')
        html = html.replace("<title>今日脉冲 · Today Pulse</title>", "<title>今日脉冲 · 琮盉 CONGHE</title>")
        inject = '''<style>
.cg-back-home{position:fixed;left:16px;bottom:16px;z-index:99999;display:inline-flex;align-items:center;gap:6px;padding:9px 15px;border-radius:999px;background:rgba(8,16,30,.86);color:#dff6ff !important;border:1px solid rgba(66,232,255,.45);font:600 13px/1 "PingFang SC","Microsoft YaHei",system-ui,sans-serif;text-decoration:none !important;backdrop-filter:blur(10px);box-shadow:0 8px 26px rgba(0,0,0,.45);letter-spacing:.02em}
.cg-back-home:hover{border-color:#42e8ff;box-shadow:0 0 0 3px rgba(66,232,255,.16),0 8px 26px rgba(0,0,0,.45)}
@media(max-width:720px){.cg-back-home{left:50%;transform:translateX(-50%);bottom:12px;padding:8px 14px}}</style>'''
        html = html.replace("</head>", inject + "\n</head>", 1)
        html = html.replace("</body>", '<a class="cg-back-home" href="/" title="返回琮盉社区">← 返回琮盉社区</a>\n</body>', 1)
        self._send(200, html, "text/html; charset=utf-8", cache="no-store")

    def _get_pulse_static(self, rel: str):
        base = PULSE_STATIC.resolve()
        target = (base / rel.lstrip("/")).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return self._not_found()
        if not target.is_file():
            return self._not_found()
        ct = PULSE_MIME.get(target.suffix.lower(), "application/octet-stream")
        try:
            data = target.read_bytes()
        except OSError:
            return self._not_found()
        if target.suffix.lower() in (".js", ".css"):
            text = data.decode("utf-8", "replace")
            text = text.replace('"/api/', '"/pulse/api/').replace("'/api/", "'/pulse/api/")
            text = text.replace("url('/api/", "url('/pulse/api/").replace('url("/api/', 'url("/pulse/api/')
            text = text.replace("/static/style.css", "/pulse/static/style.css").replace("/static/app.js", "/pulse/static/app.js")
            data = text.encode("utf-8")
            ct = "application/javascript; charset=utf-8" if target.suffix.lower() == ".js" else "text/css; charset=utf-8"
        self._send(200, data, ct, cache="no-store")

    def _get_pulse_api(self, path: str):
        if path == "/pulse/api/dashboard":
            snap = _read_json(SNAPSHOT_PATH)
            if not snap:
                return self._json({"ok": False, "error": "warming_up", "message": "首份快照正在生成…"}, 503)
            return self._json(snap)
        if path == "/pulse/api/status":
            return self._json(_pulse_status_payload())
        if path == "/pulse/api/health":
            st = _pulse_status_payload()
            return self._json({"ok": True, "service": "conghe-pulse", "time": st["server_time"], "snapshot_date": st["snapshot_date"], "running": st["running"]})
        if path == "/pulse/api/wallpaper":
            if WALLPAPER_PATH.is_file():
                return self._file_response(WALLPAPER_PATH, ctype="image/jpeg", cache="public, max-age=1800")
            return self._json({"ok": False, "error": "no_wallpaper"}, 404)
        return self._json({"ok": False, "error": "not_found"}, 404)

    def _pulse_refresh_post(self):
        ok, message = _pulse_launch_refresh("manual")
        if ok:
            return self._json({"ok": True, "started": True, "message": "数据雷达已启动"}, 202)
        return self._json(
            {"ok": False, "started": False, "error": message, "message": "已有刷新任务在运行"},
            409 if message == "running" else 500,
        )