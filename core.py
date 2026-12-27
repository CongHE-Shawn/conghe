#!/usr/bin/env python3
"""HTTP core for 琮盉 (CONGHE): request parsing, sessions, CSRF and routing."""
from __future__ import annotations

import cgi  # noqa: S404 - Python 3.11 stdlib multipart parser
import hmac
import html as html_lib
import json
import mimetypes
import os
import re
import secrets
import sys
import time
import traceback
import urllib.parse
import warnings
from datetime import datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import db
import human_verify
import media
import webui

warnings.filterwarnings("ignore", category=DeprecationWarning, module="cgi")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
LOG_DIR = BASE_DIR / "logs"
MAX_BODY = 90 * 1024 * 1024
COOKIE_NAME = "conghe_session"
SESSION_DAYS = 30

MIME = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".ico": "image/x-icon", ".txt": "text/plain; charset=utf-8",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf",
    ".pdf": "application/pdf", ".mp4": "video/mp4", ".webm": "video/webm", ".mp3": "audio/mpeg",
}


def app_log(message: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / "app.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except OSError:
        pass


def create_session(user_id: int, ip: str, ua: str) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    expires = (datetime.now() + timedelta(days=SESSION_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("DELETE FROM sessions WHERE expires_at < NOW()")
    db.execute(
        "INSERT INTO sessions (token, user_id, csrf_token, ip, user_agent, expires_at) VALUES (%s,%s,%s,%s,%s,%s)",
        (token, int(user_id), csrf, (ip or "")[:64], (ua or "")[:250], expires),
    )
    return token, csrf


class BaseHandler(BaseHTTPRequestHandler):
    server_version = "Conghe/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003
        p = getattr(self, "path", "")
        if p.startswith(("/pulse/api/status", "/pulse/api/health", "/favicon")):
            return
        sys.stderr.write("[%s] %s - %s\n" % (self.log_date_time_string(), self.address_string(), fmt % args))

    # ------------------------------------------------------------ verbs
    def do_GET(self):  # noqa: N802
        self._handle("GET")

    def do_HEAD(self):  # noqa: N802
        self._handle("GET", head=True)

    def do_POST(self):  # noqa: N802
        self._handle("POST")

    def _handle(self, method: str, head: bool = False) -> None:
        self._head = head
        self._method = method
        parsed = urllib.parse.urlparse(self.path)
        self.raw_path = parsed.path
        self.path_dec = urllib.parse.unquote(parsed.path)
        self.query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        self.fields: dict[str, list[str]] = {}
        self.files: dict[str, list[dict]] = {}
        self.json_data: dict | None = None
        self.user: dict | None = None
        self.session_token = ""
        self._extra_cookies = []
        try:
            self._load_user()
            if method == "POST":
                if not self._read_body():
                    return
                if self.path_dec == "/pulse/api/refresh":
                    return self._pulse_refresh_post()
                if self.path_dec in ("/verify", "/api/v1/verify/check", "/api/v1/client-error"):
                    return self._post_route()
                if not human_verify.gate(self, "POST"):
                    return
                if self.path_dec not in ("/login", "/register", "/api/v1/login", "/api/v1/register"):
                    if not self.user:
                        if self._wants_json():
                            return self._json({"ok": False, "error": "login_required"}, 401)
                        return self._redirect("/login", err="请先登录后再操作", next=self.path_dec)
                    if not self._csrf_ok():
                        if self._wants_json():
                            return self._json({"ok": False, "error": "csrf_failed"}, 403)
                        return self._error(403, "请求已过期", "页面可能停留太久，或安全令牌不匹配，请刷新后重试。")
                self._post_route()
            else:
                if not human_verify.gate(self, "GET"):
                    return
                self._get_route()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            app_log("unhandled error on %s %s: %s\n%s" % (method, getattr(self, "path", ""), exc, traceback.format_exc()))
            try:
                if self._wants_json():
                    self._json({"ok": False, "error": "server_error"}, 500)
                else:
                    self._error(500, "服务器打了个喷嚏", "页面暂时无法显示，请稍后再试。")
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ session
    def _load_user(self) -> None:
        token = ""
        raw = self.headers.get("Cookie", "")
        if raw:
            try:
                jar = SimpleCookie()
                jar.load(raw)
                if COOKIE_NAME in jar:
                    token = jar[COOKIE_NAME].value
            except Exception:
                token = ""
        if not token:
            return
        row = db.one(
            """SELECT s.token AS _session_token, s.csrf_token AS _csrf, u.*
               FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token = %s AND s.expires_at > NOW() LIMIT 1""",
            (token,),
        )
        if not row or row.get("status") != "active":
            return
        self.session_token = token
        row["_csrf"] = row.get("_csrf") or ""
        self.user = row
        try:
            m, n = webui.unread_counts(int(row["id"]))
            row["_unread_messages"] = m
            row["_unread_notifications"] = n
        except Exception:
            row["_unread_messages"] = 0
            row["_unread_notifications"] = 0

    def _refresh_user(self) -> None:
        if not self.user:
            return
        row = db.one("SELECT * FROM users WHERE id=%s", (self.user["id"],))
        if not row:
            return
        saved = {k: self.user.get(k) for k in ("_csrf", "_unread_messages", "_unread_notifications")}
        self.user = row
        self.user.update(saved)
        m, n = webui.unread_counts(int(row["id"]))
        self.user["_unread_messages"] = m
        self.user["_unread_notifications"] = n

    def _set_cookie(self, token: str) -> None:
        self._extra_cookies = [f"{COOKIE_NAME}={token}; Path=/; Max-Age={SESSION_DAYS * 86400}; HttpOnly; SameSite=Lax"]

    def _clear_cookie(self) -> None:
        self._extra_cookies = [f"{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"]

    # ------------------------------------------------------------ body / form
    def _read_body(self) -> bool:
        try:
            clen = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            clen = 0
        if clen < 0 or clen > MAX_BODY:
            self._error(413, "上传内容过大", "请求体积超过 90MB，请减少附件或压缩文件后重试。")
            return False
        if clen == 0:
            return True
        ctype = self.headers.get("Content-Type", "")
        if "application/json" in ctype:
            raw = self.rfile.read(clen)
            try:
                data = json.loads(raw.decode("utf-8", "replace") or "{}")
                self.json_data = data if isinstance(data, dict) else {}
            except Exception:
                self.json_data = {}
            return True
        if "multipart/form-data" in ctype:
            env = {"REQUEST_METHOD": "POST", "CONTENT_TYPE": ctype, "CONTENT_LENGTH": str(clen)}
            try:
                fs = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ=env, keep_blank_values=True)
            except Exception as exc:  # noqa: BLE001
                app_log(f"multipart parse failed: {exc}")
                self._error(400, "表单解析失败", "上传的表单格式有误，请返回重试。")
                return False
            for item in fs.list or []:
                if item.filename:
                    data = b""
                    try:
                        if item.file is not None:
                            data = item.file.read()
                    except Exception:
                        data = b""
                    name = os.path.basename((item.filename or "").replace("\\", "/"))[:200]
                    self.files.setdefault(item.name, []).append(
                        {"filename": name, "data": data, "content_type": item.type or ""}
                    )
                elif item.name:
                    self.fields.setdefault(item.name, []).append("" if item.value is None else str(item.value))
            return True
        raw = self.rfile.read(clen)
        text = raw.decode("utf-8", "replace")
        if "application/x-www-form-urlencoded" in ctype or "=" in text:
            parsed = urllib.parse.parse_qs(text, keep_blank_values=True)
            self.fields = {k: list(v) for k, v in parsed.items()}
            return True
        return True

    def _get(self, name: str, default: str = "") -> str:
        vals = self.fields.get(name)
        if vals:
            return vals[-1]
        if self.json_data and name in self.json_data and not isinstance(self.json_data[name], (dict, list)):
            return str(self.json_data[name])
        return default

    def _getlist(self, name: str) -> list[str]:
        vals = self.fields.get(name)
        if vals is not None:
            return list(vals)
        if self.json_data and isinstance(self.json_data.get(name), list):
            return [str(x) for x in self.json_data[name]]
        return []

    def _file(self, name: str) -> list[dict]:
        return list(self.files.get(name) or [])

    def _csrf_ok(self) -> bool:
        if not self.user:
            return False
        token = self.headers.get("X-CSRF-Token") or self._get("_csrf") or (self.json_data or {}).get("_csrf") or ""
        expect = self.user.get("_csrf") or ""
        return bool(expect) and hmac.compare_digest(str(token), str(expect))

    def _wants_json(self) -> bool:
        if getattr(self, "path_dec", "").startswith("/api/"):
            return True
        accept = self.headers.get("Accept", "")
        if "application/json" in accept and "text/html" not in accept:
            return True
        return self.headers.get("X-Requested-With", "").lower() == "xmlhttprequest"

    # ------------------------------------------------------------ response helpers
    def _site_base(self) -> str:
        return webui.SITE_URL or f"http://{self.headers.get('Host') or 'localhost:8899'}"

    def _page_meta(self, title: str, description: str = "", keywords: str = "", path: str = "/", image: str = "") -> dict:
        base = self._site_base().rstrip("/")
        return {
            "title": title, "description": description, "keywords": keywords,
            "url": base + path if path.startswith("/") else base + "/" + path,
            "image": (base + image) if image.startswith("/") else image,
            "site_url": base,
        }

    def _send(self, status: int, body: bytes | str, ctype: str, headers: dict | None = None, cache: str = "no-store") -> None:
        if isinstance(body, str):
            body = body.encode("utf-8")
        try:
            self.send_response(status)
            hdrs = dict(headers or {})
            hdrs.setdefault("Content-Type", ctype)
            hdrs["Content-Length"] = str(len(body))
            hdrs["Cache-Control"] = hdrs.get("Cache-Control", cache)
            hdrs.setdefault("X-Content-Type-Options", "nosniff")
            hdrs.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            hdrs.setdefault("X-Frame-Options", "SAMEORIGIN")
            for c in getattr(self, "_extra_cookies", []):
                self.send_header("Set-Cookie", c)
            self._extra_cookies = []
            for k, v in hdrs.items():
                self.send_header(k, v)
            self.end_headers()
            if not self._head and body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _html(self, content: str, status: int = 200) -> None:
        self._send(status, content, "text/html; charset=utf-8", cache="no-store")

    def _json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", cache="no-store")

    def _redirect(self, location: str, msg: str | None = None, err: str | None = None, next: str | None = None) -> None:
        if not location.startswith("/"):
            location = "/" + location
        parts = urllib.parse.urlsplit(location)
        q = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
        if msg:
            q["msg"] = [msg]
        if err:
            q["err"] = [err]
        if next:
            q["next"] = [next]
        query = urllib.parse.urlencode({k: v[-1] for k, v in q.items()})
        loc = urllib.parse.urlunsplit(("", "", parts.path or "/", query, parts.fragment))
        self._send(303, "", "text/plain; charset=utf-8", headers={"Location": loc})

    def _error(self, status: int, heading: str, text: str) -> None:
        if self._wants_json():
            return self._json({"ok": False, "error": heading, "message": text}, status)
        try:
            icons = {403: "🚫", 404: "🛰️", 413: "📦", 500: "🛠️"}
            content = webui.simple_page(self.user, f"{status} · {heading}", heading, text, icon=icons.get(status, "🛸"))
        except Exception:
            content = f"<!doctype html><meta charset='utf-8'><h1>{status} {html_lib.escape(heading)}</h1><p>{html_lib.escape(text)}</p>"
        self._html(content, status)

    def _not_found(self, text: str = "你要找的页面不存在，可能已被移走或从未出现过。") -> None:
        self._error(404, "这里什么也没有", text)

    def _file_response(self, path: Path, ctype: str | None = None, cache: str = "no-cache",
                       download_name: str | None = None, extra_headers: dict | None = None) -> None:
        if not path.is_file():
            return self._not_found()
        try:
            size = path.stat().st_size
        except OSError:
            return self._error(500, "文件读取失败", "服务器暂时无法读取该文件。")
        ct = ctype or MIME.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        headers = dict(extra_headers or {})
        if download_name:
            clean = re.sub(r"[\r\n\"]+", " ", download_name).strip() or ("file" + path.suffix)
            ascii_fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", clean) or ("file" + path.suffix)
            headers["Content-Disposition"] = f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{urllib.parse.quote(clean)}"
        headers["Accept-Ranges"] = "bytes"
        # 安卓原生 VideoView / 浏览器拖动进度都依赖 Range（206）；原来只回 200 全量会导致手机端黑屏不播放
        rng = (self.headers.get("Range") or "").strip()
        start, end = 0, size - 1
        partial = False
        m = re.match(r"bytes=(\d*)-(\d*)", rng)
        if m and size > 0 and (m.group(1) or m.group(2)):
            try:
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                else:
                    suffix = int(m.group(2))
                    start = max(0, size - suffix)
                    end = size - 1
                if start >= size or end < start:
                    headers["Content-Range"] = f"bytes */{size}"
                    return self._send(416, b"", "text/plain; charset=utf-8", headers=headers)
                end = min(end, size - 1)
                partial = True
            except ValueError:
                start, end, partial = 0, size - 1, False
        length = max(0, end - start + 1) if size > 0 else 0
        try:
            if length == 0:
                data = b""
            else:
                with path.open("rb") as f:
                    f.seek(start)
                    data = f.read(length)
        except OSError:
            return self._error(500, "文件读取失败", "服务器暂时无法读取该文件。")
        if partial:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            self._send(206, data, ct, headers=headers, cache=cache)
        else:
            self._send(200, data, ct, headers=headers, cache=cache)

    def _safe_next(self, target: str, default: str = "/") -> str:
        target = (target or "").strip()
        if target.startswith("/") and not target.startswith("//") and "\r" not in target and "\n" not in target:
            return target
        return default

    # ------------------------------------------------------------ social helpers
    def _notify(self, user_id: int, actor_id: int | None, ntype: str, text: str, url: str = "") -> None:
        try:
            if not user_id:
                return
            db.execute(
                "INSERT INTO notifications (user_id, actor_id, type, text, url) VALUES (%s,%s,%s,%s,%s)",
                (int(user_id), actor_id, ntype, str(text)[:290], str(url)[:250]),
            )
        except Exception as exc:  # noqa: BLE001
            app_log(f"notify failed: {exc}")

    def _notify_admins(self, actor_id: int | None, ntype: str, text: str, url: str = "") -> None:
        try:
            for r in db.query("SELECT id FROM users WHERE role='admin' AND status='active'"):
                self._notify(int(r["id"]), actor_id, ntype, text, url)
        except Exception:
            pass

    # ------------------------------------------------------------ master routing
    def _get_route(self) -> None:
        path = self.path_dec
        q = self.query
        if path.startswith("/api/v1/"):
            return self._api_get(path[len("/api/v1/"):])
        if path == "/pulse":
            return self._get_pulse()
        if path.startswith("/pulse/static/"):
            return self._get_pulse_static(path[len("/pulse/static/"):])
        if path.startswith("/pulse/api/"):
            return self._get_pulse_api(path)
        m = re.fullmatch(r"/pulse/read/([^/]+)", path)
        if m:
            return self._get_pulse_read(m.group(1))
        m = re.fullmatch(r"/pulse/hot/([^/]+)/(\d+)", path)
        if m:
            return self._get_pulse_hot(m.group(1), int(m.group(2)))
        if path == "/favicon.ico":
            return self._get_serve_static("favicon.svg")
        if path.startswith("/static/"):
            return self._get_serve_static(path[len("/static/"):])
        if path.startswith("/downloads/"):
            return self._get_serve_release(path[len("/downloads/"):])
        if path.startswith("/uploads/"):
            rest = path[len("/uploads/"):]
            if "/" in rest:
                kind, rel = rest.split("/", 1)
                if kind in ("avatars", "covers", "messages", "media"):
                    return self._get_serve_upload(kind, rel)
            return self._not_found()
        if path.startswith("/theme-assets/"):
            rest = path[len("/theme-assets/"):]
            if "/" in rest:
                slug, rel = rest.split("/", 1)
                return self._get_serve_theme_asset(slug, rel)
            return self._not_found()

        exact = {
            "/": self._get_home,
            "/videos": self._get_videos,
            "/download": self._get_download_page,
            "/explore": self._get_explore,
            "/bookmarks": self._get_bookmarks,
            "/compose": self._get_compose,
            "/ai": self._get_ai,
            "/ai/chat": self._get_ai_chat,
            "/ai/new": self._get_ai_new,
            "/login": self._get_login,
            "/register": self._get_register,
            "/verify": self._get_verify,
            "/settings/realname": self._get_realname_page,
            "/admin/realname": self._get_admin_realname,
            "/logout": self._get_logout_info,
            "/write": self._get_write,
            "/messages": self._get_messages,
            "/notifications": self._get_notifications,
            "/drafts": self._get_drafts,
            "/settings/profile": self._get_settings_profile,
            "/themes": self._get_themes,
            "/plugins": self._get_plugins,
            "/admin": self._get_admin,
            "/admin/posts": self._get_admin_posts,
            "/admin/comments": self._get_admin_comments,
            "/admin/users": self._get_admin_users,
            "/admin/categories": self._get_admin_categories,
            "/admin/settings": self._get_admin_settings,
            "/users": self._get_users,
            "/archive": self._get_archive,
            "/search": self._get_search,
            "/robots.txt": self._get_robots,
        }
        if path in exact:
            return exact[path]()
        m = re.fullmatch(r"/ai/(\d+)/edit", path)
        if m:
            return self._get_ai_edit(int(m.group(1)))

        # plugin routes (/feed, /sitemap.xml ...)
        res = plugins_run_route(path, self)
        if res is not None:
            return res

        m = re.fullmatch(r"/post/([^/]+)", path)
        if m:
            return self._get_post(m.group(1))
        m = re.fullmatch(r"/edit/(\d+)", path)
        if m:
            return self._get_edit(int(m.group(1)))
        m = re.fullmatch(r"/user/([^/]+)", path)
        if m:
            return self._get_profile(m.group(1))
        m = re.fullmatch(r"/messages/([^/]+)", path)
        if m:
            return self._get_conversation(m.group(1))
        m = re.fullmatch(r"/p/([^/]+)/edit", path)
        if m:
            return self._get_post_edit(m.group(1))
        m = re.fullmatch(r"/category/([^/]+)", path)
        if m:
            return self._get_category(m.group(1))
        m = re.fullmatch(r"/tag/([^/]+)", path)
        if m:
            return self._get_tag(m.group(1))
        m = re.fullmatch(r"/download/(\d+)", path)
        if m:
            return self._get_download(int(m.group(1)))
        return self._not_found()

    def _post_route(self) -> None:
        path = self.path_dec
        if path.startswith("/api/v1/"):
            return self._api_post(path[len("/api/v1/"):])
        exact = {
            "/logout": self._post_logout,
            "/login": self._post_login,
            "/register": self._post_register,
            "/verify": self._post_verify,
            "/settings/realname": self._post_realname_page,
            "/write": self._post_write,
            "/compose": self._post_compose,
            "/ai/new": self._post_ai_new,
            "/settings/profile": self._post_settings_profile,
            "/themes/upload": self._post_theme_upload,
            "/plugins/upload": self._post_plugin_upload,
            "/admin/categories": self._post_admin_categories,
            "/admin/settings": self._post_admin_settings,
            "/api/preview": self._post_api_preview,
        }
        if path in exact:
            return exact[path]()

        m = re.fullmatch(r"/themes/([^/]+)/activate", path)
        if m:
            return self._post_theme_activate(m.group(1))
        m = re.fullmatch(r"/themes/([^/]+)/delete", path)
        if m:
            return self._post_theme_delete(m.group(1))
        m = re.fullmatch(r"/plugins/([^/]+)/toggle", path)
        if m:
            return self._post_plugin_toggle(m.group(1))
        m = re.fullmatch(r"/edit/(\d+)", path)
        if m:
            return self._post_edit(int(m.group(1)))
        m = re.fullmatch(r"/post/([^/]+)/comment", path)
        if m:
            return self._post_comment(m.group(1))
        m = re.fullmatch(r"/post/([^/]+)/like", path)
        if m:
            return self._post_like(m.group(1))
        m = re.fullmatch(r"/post/([^/]+)/repost", path)
        if m:
            return self._post_repost(m.group(1))
        m = re.fullmatch(r"/post/([^/]+)/bookmark", path)
        if m:
            return self._post_bookmark(m.group(1))
        m = re.fullmatch(r"/ai/(\d+)/generate", path)
        if m:
            return self._post_ai_generate(int(m.group(1)))
        m = re.fullmatch(r"/ai/(\d+)/video", path)
        if m:
            return self._post_ai_video(int(m.group(1)))
        m = re.fullmatch(r"/ai/(\d+)/edit", path)
        if m:
            return self._post_ai_edit(int(m.group(1)))
        m = re.fullmatch(r"/ai/(\d+)/delete", path)
        if m:
            return self._post_ai_delete(int(m.group(1)))
        m = re.fullmatch(r"/post/([^/]+)/delete", path)
        if m:
            return self._post_delete(m.group(1))
        m = re.fullmatch(r"/user/([^/]+)/follow", path)
        if m:
            return self._post_follow(m.group(1))
        m = re.fullmatch(r"/messages/([^/]+)", path)
        if m:
            return self._post_conversation(m.group(1))
        m = re.fullmatch(r"/messages/([^/]+)/(accept|reject)", path)
        if m:
            return self._post_message_request(m.group(1), m.group(2))
        m = re.fullmatch(r"/p/([^/]+)/edit", path)
        if m:
            return self._post_post_edit(m.group(1))
        m = re.fullmatch(r"/post/([^/]+)/vote", path)
        if m:
            return self._post_poll_vote(m.group(1))
        m = re.fullmatch(r"/user/([^/]+)/(block|mute)", path)
        if m:
            return self._post_user_relation(m.group(1), m.group(2))
        if path == "/settings/muted-words":
            return self._post_muted_word_add()
        if path == "/settings/muted-words/delete":
            return self._post_muted_word_delete()
        m = re.fullmatch(r"/admin/posts/(\d+)/(approve|reject|pin|unpin|publish|delete|ai-retry)", path)
        if m:
            return self._post_admin_post_action(int(m.group(1)), m.group(2))
        m = re.fullmatch(r"/admin/comments/(\d+)/(approve|reject|delete)", path)
        if m:
            return self._post_admin_comment_action(int(m.group(1)), m.group(2))
        m = re.fullmatch(r"/admin/users/(\d+)/(role|status)", path)
        if m:
            return self._post_admin_user_action(int(m.group(1)), m.group(2))
        m = re.fullmatch(r"/admin/realname/(\d+)/(approve|reject)", path)
        if m:
            return self._post_admin_realname_action(int(m.group(1)), m.group(2))
        m = re.fullmatch(r"/admin/categories/(\d+)/delete", path)
        if m:
            return self._post_admin_category_delete(int(m.group(1)))
        return self._not_found()


import plugins  # noqa: E402  (imported after helpers to avoid any cycle at load time)


def plugins_run_route(path: str, handler: BaseHandler):
    """Run a plugin-registered route and send its tuple response."""
    try:
        plugins.load_plugins()
    except Exception as exc:  # noqa: BLE001
        app_log(f"plugins load failed: {exc}")
    ctx = {
        "path": path,
        "query": handler.query,
        "user": handler.user,
        "site": db.settings(),
        "site_url": handler._site_base(),
        "method": handler._method,
    }
    for slug, item in plugins.loaded_plugins().items():
        fn = item["api"].routes.get(path)
        if fn:
            try:
                res = fn(ctx)
            except Exception as exc:  # noqa: BLE001
                app_log(f"plugin route {slug} {path} failed: {exc}\n{traceback.format_exc()}")
                handler._error(500, "插件路由出错", f"插件 {slug} 处理该请求时出错。")
                return True
            if res is None:
                return False
            status, headers, body = res
            handler._send(int(status), body, headers.get("Content-Type", "text/plain; charset=utf-8"), headers=headers)
            return True
    return None