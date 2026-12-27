#!/usr/bin/env python3
"""琮盉 (CONGHE) — 多用户动态社区 · 今日脉冲 · AI 审核.

Pure Python standard library HTTP server + local MySQL + local Ollama.
Run: /usr/bin/python3 app.py
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import core  # noqa: E402
import db  # noqa: E402
import media  # noqa: E402
import moderation_vision  # noqa: E402
import plugins  # noqa: E402
import seed  # noqa: E402
import social_extra  # noqa: E402
import themes  # noqa: E402
from routes_admin import AdminRoutes  # noqa: E402
from routes_api import APIRoutes  # noqa: E402
from routes_content import ContentRoutes  # noqa: E402
from routes_pulse import PulseRoutes  # noqa: E402
from routes_site import SiteRoutes  # noqa: E402
from routes_social import SocialRoutes  # noqa: E402
from routes_ui_more import UIMoreRoutes  # noqa: E402
from routes_ui_admin import UIAdminRoutes  # noqa: E402
from routes_verify import VerifyRoutes  # noqa: E402


class Handler(APIRoutes, VerifyRoutes, UIMoreRoutes, UIAdminRoutes, SocialRoutes, PulseRoutes, SiteRoutes, ContentRoutes, AdminRoutes, core.BaseHandler):
    pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128
    address_family = socket.AF_INET6

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except OSError:
                pass
        super().server_bind()


def init_app() -> None:
    media.ensure_dirs()
    (BASE_DIR / "logs").mkdir(parents=True, exist_ok=True)
    themes.THEMES_DIR.mkdir(parents=True, exist_ok=True)
    plugins.PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    db.ensure_schema()
    db.ensure_default_settings()
    # Migration for existing installs: 评论默认 AI 通过即公开，人工复核为可选项
    row = db.one("SELECT v FROM settings WHERE k='comment_need_review'")
    if row is None:
        db.save_setting("comment_need_review", "0")
    themes.sync_builtin_themes()
    plugins.sync_plugins()
    plugins.load_plugins(force=True)
    # 新一轮改版：旧版默认主题 deepspace 自动迁到白色清爽的 clean，其余用户自选主题保留
    if db.setting("active_theme", "clean") == "deepspace":
        db.save_setting("active_theme", "clean")
    for k, old_val, new_val in (
        ("site_tagline", "记录、分享与连接，把世界收进这一座小站。", "记录、分享，和一群有意思的人聊聊天。"),
        ("site_description", "琮盉是一个带全站 AI 审核、主题、插件、私信和今日情报面板的多用户动态社区。", "琮盉是一个轻量开放的多用户社区与博客，支持发帖、长文、私信、AI 作家和今日热点。"),
        ("footer_text", "琮盉 CONGHE · 由热爱驱动的小站", "琮盉 CONGHE · 自托管社区"),
    ):
        cur = db.one("SELECT v FROM settings WHERE k=%s", (k,))
        if cur and cur.get("v") == old_val:
            db.save_setting(k, new_val)
    if int(db.scalar("SELECT COUNT(*) FROM users")) == 0:
        result = seed.seed_all()
        core.app_log(f"auto-seed completed: {result}")
    else:
        try:
            seed.ensure_builtin_ai()
        except Exception as exc:  # noqa: BLE001
            core.app_log(f"ensure_builtin_ai warning: {exc}")
    db.settings(force=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="琮盉 CONGHE server")
    parser.add_argument("--host", default=os.environ.get("HOST", db.CONFIG.get("host", "0.0.0.0")))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", db.CONFIG.get("port", 8899))))
    parser.add_argument("--init-only", action="store_true", help="initialize schema/themes/plugins/seed then exit")
    args = parser.parse_args()

    t0 = time.time()
    init_app()
    core.app_log(f"init_app ok in {time.time() - t0:.2f}s")
    if args.init_only:
        s = db.settings()
        print("CONGHE initialized:", {"site": s.get("site_name"), "users": db.scalar("SELECT COUNT(*) FROM users"),
                                      "posts": db.scalar("SELECT COUNT(*) FROM posts"), "themes": db.scalar("SELECT COUNT(*) FROM themes"),
                                      "plugins": db.scalar("SELECT COUNT(*) FROM plugins")})
        return

    host = (args.host or "").strip()
    if host in ("", "0.0.0.0", "::", "*"):
        Server.address_family = socket.AF_INET6
        bind_host = "::"
        display_host = "[::] (IPv4 + IPv6 双栈)"
    elif ":" in host:
        Server.address_family = socket.AF_INET6
        bind_host = host
        display_host = f"[{host}]"
    else:
        Server.address_family = socket.AF_INET
        bind_host = host
        display_host = host
    threading.Thread(target=social_extra.scheduler_loop, name="scheduled-posts", daemon=True).start()
    threading.Thread(target=moderation_vision.start_worker, name="media-moderation-boot", daemon=True).start()
    server = Server((bind_host, args.port), Handler)
    core.app_log(f"server listening on {bind_host}:{args.port}")
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 琮盉 CONGHE listening on http://{display_host}:{args.port}", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()