#!/usr/bin/env python3
"""JSON API v1 for the native Android app (and any other client).

Mounted under /api/v1/ by core.BaseHandler. Cookie session + X-CSRF-Token
works exactly like the web UI; login/register are CSRF-exempt.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
import secrets
from datetime import date, datetime, timedelta
import time
from pathlib import Path

import auth as authlib
import db
import human_verify
import media
import moderation
import moderation_flow
import realname
import social_extra
import webui
from webui import esc  # noqa: F401

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / ".state"
IPV6_STATE = STATE_DIR / "server_ipv6.json"
PULSE_DIR = ROOT / "pulse"
SNAPSHOT_PATH = PULSE_DIR / "data" / "snapshot.json"


def _iso(v):
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return str(v)


def _json_load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _user_dict(u: dict, private: bool = False) -> dict:
    if not u:
        return {}
    d = {
        "id": int(u.get("id") or 0),
        "username": u.get("username") or "",
        "display_name": u.get("display_name") or u.get("username") or "",
        "avatar": u.get("avatar") or "",
        "bio": u.get("bio") or "",
        "role": u.get("role") or "user",
        "is_ai": bool(int(u.get("is_ai") or 0)),
        "realname_verified": realname.is_verified(u),
        "created_at": _iso(u.get("created_at")),
    }
    if private:
        d.update({
            "email": u.get("email") or "",
            "realname_status": realname.status_of(u),
            "realname_name": u.get("realname_name") or "",
            "unread_messages": int(u.get("_unread_messages") or 0),
            "unread_notifications": int(u.get("_unread_notifications") or 0),
            "csrf": u.get("_csrf") or "",
        })
    return d


def _post_dict(p: dict, base: str = "", viewer: dict | None = None, reveal: bool = False) -> dict:
    sensitive = bool(int(p.get("is_sensitive") or 0))
    allowed = bool(sensitive and reveal and realname.is_verified(viewer))
    locked = bool(sensitive and not allowed)
    cover = p.get("cover") or ""
    if cover.startswith("/"):
        cover = base + cover
    media_url = p.get("media_url") or ""
    if media_url.startswith("/"):
        media_url = base + media_url
    uid = int((viewer or {}).get("id") or 0)
    poll = None if locked else social_extra.poll_data(p, uid)
    return {
        "id": int(p.get("id") or 0),
        "slug": p.get("slug") or "",
        "title": "" if locked else (p.get("title") or ""),
        "excerpt": "" if locked else (p.get("excerpt") or ""),
        "content": "" if locked else (p.get("content") or ""),
        "cover": "" if locked else cover,
        "media_url": "" if locked else media_url,
        "media_type": "" if locked else (p.get("media_type") or ""),
        "poll": poll,
        "reply_policy": social_extra.normalize_reply_policy(p.get("reply_policy") or "everyone"),
        "can_reply": bool(not locked and social_extra.can_reply(p, viewer)) if viewer else True,
        "ai_retry_after": _iso(p.get("ai_retry_after")),
        "ai_retry_count": int(p.get("ai_retry_count") or 0),
        "ai_can_retry": moderation_flow.is_ai_unavailable(p) if (viewer and viewer.get("role") == "admin") else False,
        "edited_at": _iso(p.get("edited_at")),
        "is_edited": bool(p.get("edited_at")),
        "scheduled_at": _iso(p.get("scheduled_at")),
        "kind": p.get("kind") or "short",
        "status": p.get("status") or "published",
        "is_sensitive": sensitive,
        "sensitive": sensitive,
        "locked": locked,
        "can_reveal": bool(sensitive and realname.is_verified(viewer)),
        "created_at": _iso(p.get("published_at") or p.get("created_at")),
        "updated_at": _iso(p.get("updated_at")),
        "category": {
            "name": p.get("category_name") or "",
            "slug": p.get("category_slug") or "",
            "color": p.get("category_color") or "",
        } if p.get("category_name") else None,
        "author": {
            "id": int(p.get("user_id") or 0),
            "username": p.get("author_username") or "",
            "display_name": p.get("author_name") or p.get("author_username") or "",
            "avatar": p.get("author_avatar") or "",
            "bio": p.get("author_bio") or "",
            "is_ai": bool(int(p.get("author_is_ai") or 0)),
            "role": p.get("author_role") or "user",
            "realname_verified": bool(p.get("author_realname_status") == "approved" or p.get("author_role") == "admin"),
        },
        "counts": {
            "likes": int(p.get("likes_count") or 0),
            "comments": int(p.get("comments_count") or 0),
            "reposts": int(p.get("reposts_count") or 0),
            "views": int(p.get("views") or 0),
        },
        "liked": bool(int(p.get("liked") or 0)),
        "bookmarked": bool(int(p.get("bookmarked") or 0)),
        "reposted": bool(int(p.get("reposted") or 0)),
        "is_pinned": bool(int(p.get("is_pinned") or 0)),
        "quote_post_id": int(p["quote_post_id"]) if p.get("quote_post_id") else None,
    }


class APIRoutes:
    # ------------------------------------------------------------------ helpers
    def _api_ok(self, data: dict | None = None, **extra) -> None:
        payload = {"ok": True}
        if data:
            payload.update(data)
        payload.update(extra)
        self._json(payload, 200)

    def _api_err(self, error: str, message: str = "", status: int = 400) -> None:
        self._json({"ok": False, "error": error, "message": message or error}, status)

    def _api_q(self, name: str, default: str = "") -> str:
        vals = self.query.get(name) if getattr(self, "query", None) else None
        return (vals[-1] if vals else default) or default

    def _api_base(self) -> str:
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
        return f"{proto}://{self.headers.get('Host') or '127.0.0.1:8899'}".rstrip("/")

    def _api_require_user(self) -> dict | None:
        if not self.user:
            self._api_err("login_required", "请先登录", 401)
            return None
        return self.user

    def _api_select(self) -> str:
        from routes_social import POST_SELECT
        return POST_SELECT

    # ------------------------------------------------------------------ GET
    def _api_get(self, sub: str) -> None:
        path = "/" + sub.strip("/")
        if path == "/server-info":
            return self._api_server_info()
        if path == "/verify/status":
            return self._api_verify_status()
        if path == "/verify/challenge":
            return self._api_verify_challenge()
        if path == "/me/realname":
            return self._api_realname_get()
        if path == "/feed":
            return self._api_feed()
        if path == "/explore":
            return self._api_explore()
        if path == "/videos":
            return self._api_videos()
        if path == "/search":
            return self._api_search()
        if path == "/me":
            return self._api_me()
        if path == "/notifications":
            return self._api_notifications()
        if path == "/bookmarks":
            return self._api_bookmarks()
        if path == "/messages":
            return self._api_messages_list()
        if path == "/unread":
            return self._api_unread()
        if path == "/stream":
            return self._api_stream()
        if path == "/mutes":
            return self._api_mutes()
        if path == "/ai/authors":
            return self._api_ai_authors()
        if path == "/ai/author/options":
            return self._api_ai_author_options()
        if path == "/updates/android":
            return self._api_update_manifest("android")
        if path == "/updates/desktop":
            return self._api_update_manifest("desktop")
        if path == "/pulse":
            return self._api_pulse()
        if path == "/pulse/read":
            return self._api_pulse_read()
        if path == "/admin/overview":
            return self._api_admin_overview()
        if path == "/admin/posts":
            return self._api_admin_posts()
        if path == "/admin/comments":
            return self._api_admin_comments()
        if path == "/admin/users":
            return self._api_admin_users()
        if path == "/admin/settings":
            return self._api_admin_settings_get()
        m = re.fullmatch(r"/posts/([^/]+)", path)
        if m:
            return self._api_post_detail(m.group(1))
        m = re.fullmatch(r"/users/([^/]+)", path)
        if m:
            return self._api_user_profile(m.group(1))
        m = re.fullmatch(r"/messages/([^/]+)", path)
        if m:
            return self._api_message_thread(m.group(1))
        return self._api_err("not_found", "接口不存在", 404)

    def _api_server_info(self) -> None:
        ipv6 = _json_load(IPV6_STATE) or {}
        settings = db.settings()
        disc_default = "https://api.github.com/repos/CongHE-Shawn/conghe/contents/server-address.json?ref=main"
        server_url = ipv6.get("public_url") or ipv6.get("url") or ""
        data = {
            "name": settings.get("site_name", "琮盉"),
            "description": settings.get("site_tagline", ""),
            "version": "2.1",
            "time": datetime.now().isoformat(timespec="seconds"),
            "url": server_url,
            "ipv6": ipv6,
            "discovery_url": ipv6.get("discovery_url") or settings.get("discovery_url") or disc_default,
            "public_url": ipv6.get("public_url") or "",
            "ddns": {"ok": bool(ipv6.get("ddns_ok")), "msg": ipv6.get("ddns_msg") or ""},
            "features": ["feed", "compose", "comments", "like", "repost", "bookmark", "follow", "messages", "notifications", "ai_authors", "ai_chat", "profile_edit", "avatar_upload", "password_change", "pulse", "ipv6_ddns", "human_verify", "sensitive_content", "realname", "block_mute_words", "dm_media_requests", "poll", "post_media", "schedule", "reply_policy", "edit_post", "realtime_unread", "ai_video", "video_feed", "ai_video_create", "ai_video_cartoon", "ai_video_scenes", "admin_mobile", "video_range", "ai_author_manage", "auto_update", "desktop_client"],
        }
        data.update(human_verify.verify_info(self))
        self._api_ok(data)

    def _api_feed(self) -> None:
        tab = (self._api_q("tab", "foryou") or "foryou").strip()
        if tab in ("for-you", "for_you"):
            tab = "foryou"
        if tab not in ("foryou", "following"):
            tab = "foryou"
        try:
            page = max(1, int(self._api_q("page", "1") or 1))
        except ValueError:
            page = 1
        uid = int(self.user["id"]) if self.user else 0
        items, has_more = self._feed_page(tab, page, uid)
        base = self._api_base()
        out = []
        for it in items:
            p = it["post"]
            reposter = it.get("reposter") or {}
            out.append({
                "type": it.get("type") or "post",
                "reposter": {
                    "username": reposter.get("username") or "",
                    "display_name": reposter.get("display_name") or reposter.get("username") or "",
                } if reposter else None,
                "post": _post_dict(p, base, self.user),
            })
        self._api_ok({"items": out, "has_more": bool(has_more), "page": page, "tab": tab})

    def _api_videos(self) -> None:
        uid = int(self.user["id"]) if self.user else 0
        try:
            limit = max(1, min(50, int(self._api_q("limit", "20") or 20)))
        except ValueError:
            limit = 20
        before = (self._api_q("before_id", "") or "").strip()
        params = [uid, uid, uid]
        where = "WHERE p.status='published' AND p.media_type='video' AND u.is_ai=1 AND COALESCE(p.is_sensitive,0)=0"
        if before.isdigit():
            where += " AND p.id < %s"
            params.append(int(before))
        params.append(limit)
        rows = db.query(
            self._api_select() + where + " ORDER BY COALESCE(p.published_at, p.created_at) DESC, p.id DESC LIMIT %s",
            tuple(params),
        )
        rows = social_extra.filter_posts(rows, uid)
        base = self._api_base()
        items = [_post_dict(p, base, self.user) for p in rows]
        self._api_ok({"items": items, "count": len(items), "has_more": len(items) >= limit,
                      "next_before_id": int(items[-1]["id"]) if items else None})

    def _api_explore(self) -> None:
        uid = int(self.user["id"]) if self.user else 0
        tags = db.query("SELECT t.name, t.slug, COUNT(pt.post_id) AS n FROM tags t JOIN post_tags pt ON pt.tag_id=t.id GROUP BY t.id ORDER BY n DESC LIMIT 12")
        users = db.query(
            """SELECT u.id, u.username, u.display_name, u.avatar, u.bio, u.role, u.is_ai,
                      (SELECT COUNT(*) FROM follows f WHERE f.following_id=u.id) AS followers_count,
                      EXISTS(SELECT 1 FROM follows f WHERE f.follower_id=%s AND f.following_id=u.id) AS is_following
               FROM users u WHERE u.status='active' ORDER BY u.is_ai DESC, followers_count DESC, u.id ASC LIMIT 12""", (uid,))
        snap = _json_load(SNAPSHOT_PATH) or {}
        hot = []
        for hl in (snap.get("hotlists") or []):
            for it in (hl.get("items") or [])[:5]:
                hot.append({"list": hl.get("name") or "", "rank": int(it.get("rank") or 0), "title": it.get("title") or "", "heat": it.get("heat") or "", "url": it.get("url") or ""})
        self._api_ok({
            "tags": [{"name": t["name"], "slug": t["slug"], "count": int(t["n"] or 0)} for t in tags],
            "suggested_users": [_user_dict(u) | {"followers_count": int(u.get("followers_count") or 0), "is_following": bool(int(u.get("is_following") or 0))} for u in users],
            "hot": hot[:20],
        })

    def _api_search(self) -> None:
        q = (self._api_q("q", "") or "").strip()
        if not q:
            return self._api_err("bad_request", "请输入搜索关键词", 400)
        like = "%" + q.replace("%", "").replace("_", "") + "%"
        uid = int(self.user["id"]) if self.user else 0
        users = db.query(
            """SELECT id, username, display_name, avatar, bio, role, is_ai, created_at,
                      EXISTS(SELECT 1 FROM follows f WHERE f.follower_id=%s AND f.following_id=users.id) AS is_following
               FROM users
               WHERE status='active' AND (username LIKE %s OR display_name LIKE %s OR bio LIKE %s)
               ORDER BY is_ai DESC, id ASC LIMIT 8""", (uid, like, like, like))
        posts = db.query(
            self._api_select() + "WHERE p.status='published' AND (p.title LIKE %s OR p.content LIKE %s OR p.excerpt LIKE %s) "
            "ORDER BY COALESCE(p.published_at, p.created_at) DESC LIMIT 30", (uid, uid, uid, like, like, like))
        posts = social_extra.filter_posts(posts, uid)
        base = self._api_base()
        self._api_ok({"q": q, "users": [_user_dict(u) | {"is_following": bool(int(u.get("is_following") or 0))} for u in users], "posts": [_post_dict(p, base, self.user) for p in posts]})

    def _api_me(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        snap = social_extra.unread_snapshot(int(u["id"]))
        d = _user_dict(u, private=True)
        d.update({"unread_messages": snap["messages"], "unread_notifications": snap["notifications"], "unread_requests": snap["requests"]})
        self._api_ok({"user": d, "unread": snap})

    def _api_notifications(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        rows = db.query(
            """SELECT n.*, u.username AS actor_username, u.display_name AS actor_name, u.avatar AS actor_avatar
               FROM notifications n LEFT JOIN users u ON u.id=n.actor_id
               WHERE n.user_id=%s ORDER BY n.created_at DESC, n.id DESC LIMIT 100""", (uid,))
        items = [{
            "id": int(r["id"]), "type": r.get("type") or "system", "text": r.get("text") or "",
            "url": r.get("url") or "", "read": bool(int(r.get("is_read") or 0)),
            "created_at": _iso(r.get("created_at")),
            "actor": _user_dict({"id": r.get("actor_id"), "username": r.get("actor_username"), "display_name": r.get("actor_name"), "avatar": r.get("actor_avatar")}) if r.get("actor_username") else None,
        } for r in rows]
        db.execute("UPDATE notifications SET is_read=1 WHERE user_id=%s AND is_read=0", (uid,))
        self._api_ok({"items": items})

    def _api_bookmarks(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        rows = db.query(
            self._api_select() + "JOIN bookmarks bm ON bm.post_id=p.id AND bm.user_id=%s WHERE p.status='published' ORDER BY bm.created_at DESC LIMIT 60",
            (uid, uid, uid, uid))
        rows = social_extra.filter_posts(rows, uid)
        base = self._api_base()
        self._api_ok({"items": [_post_dict(p, base, self.user) for p in rows]})

    def _api_post_detail(self, slug: str) -> None:
        uid = int(self.user["id"]) if self.user else 0
        row = db.one(self._api_select() + "WHERE p.slug=%s", (uid, uid, uid, slug))
        if not row or (row.get("status") != "published" and not (self.user and (self.user.get("role") == "admin" or int(row.get("user_id") or 0) == uid))):
            return self._api_err("not_found", "帖子不存在", 404)
        if uid and social_extra.is_blocked_between(uid, int(row.get("user_id") or 0)):
            return self._api_err("blocked", "你们之间存在拉黑关系，无法查看这条帖子", 403)
        base = self._api_base()
        sensitive = bool(int(row.get("is_sensitive") or 0))
        verified = realname.is_verified(self.user)
        reveal = (self._api_q("reveal", "") or "").strip() == "1"
        if sensitive:
            if not verified:
                return self._api_err("realname_required", "此帖子包含敏感内容，完成实名认证并经站长审核通过后才能查看", 403)
            if not reveal and not (self.user and (self.user.get("role") == "admin" or int(row.get("user_id") or 0) == uid)):
                return self._api_ok({"post": _post_dict(row, base, self.user, reveal=False), "comments": [], "quote": None, "locked": True})
        comments = db.query(
            """SELECT c.*, u.username, u.display_name, u.avatar, u.is_ai FROM comments c JOIN users u ON u.id=c.user_id
               WHERE c.post_id=%s AND c.status='approved' ORDER BY c.id ASC LIMIT 200""", (row["id"],))
        comments = social_extra.filter_comments(comments, uid)
        c_list = [{
            "id": int(c["id"]), "content": c.get("content") or "", "created_at": _iso(c.get("created_at")),
            "parent_id": int(c["parent_id"]) if c.get("parent_id") else None,
            "author": _user_dict({"id": c.get("user_id"), "username": c.get("username"), "display_name": c.get("display_name"), "avatar": c.get("avatar"), "is_ai": c.get("is_ai")}),
        } for c in comments]
        quote = None
        if row.get("quote_post_id"):
            q = db.one("SELECT p.*, u.username AS author_username, u.display_name AS author_name, u.avatar AS author_avatar FROM posts p JOIN users u ON u.id=p.user_id WHERE p.id=%s", (row["quote_post_id"],))
            if q:
                quote = _post_dict(q, base, self.user, reveal=verified)
        if uid:
            try:
                import recommender
                recommender.mark_pinned_viewed(uid, int(row.get("id") or 0))
            except Exception:
                pass
        self._api_ok({"post": _post_dict(row, base, self.user, reveal=True), "comments": c_list, "quote": quote})

    def _api_user_profile(self, username: str) -> None:
        u = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not u or u.get("status") != "active":
            return self._api_err("not_found", "用户不存在", 404)
        uid = int(self.user["id"]) if self.user else 0
        rows = db.query(
            self._api_select() + "WHERE p.user_id=%s AND p.status='published' ORDER BY p.is_pinned DESC, COALESCE(p.published_at, p.created_at) DESC LIMIT 60",
            (uid, uid, uid, u["id"]))
        followers = int(db.scalar("SELECT COUNT(*) FROM follows WHERE following_id=%s", (u["id"],)) or 0)
        following = int(db.scalar("SELECT COUNT(*) FROM follows WHERE follower_id=%s", (u["id"],)) or 0)
        post_count = int(db.scalar("SELECT COUNT(*) FROM posts WHERE user_id=%s AND status='published'", (u["id"],)) or 0)
        is_following = bool(self.user and db.one("SELECT 1 AS x FROM follows WHERE follower_id=%s AND following_id=%s", (uid, u["id"])))
        is_blocked = bool(uid and uid != int(u["id"]) and social_extra.has_blocked(uid, int(u["id"])))
        is_muted = bool(uid and uid != int(u["id"]) and social_extra.is_muted(uid, int(u["id"])))
        blocked_me = bool(uid and uid != int(u["id"]) and db.one("SELECT 1 AS x FROM blocks WHERE blocker_id=%s AND blocked_id=%s", (int(u["id"]), uid)))
        if is_blocked or blocked_me:
            rows = []
        else:
            rows = social_extra.filter_posts(rows, uid) if uid != int(u["id"]) else rows
        base = self._api_base()
        self._api_ok({
            "user": _user_dict(u) | {"followers": followers, "following": following, "posts_count": post_count, "is_following": bool(is_following and not is_blocked and not blocked_me), "is_self": bool(uid and uid == int(u["id"])), "is_blocked": is_blocked, "blocked_me": blocked_me, "is_muted": is_muted},
            "posts": [_post_dict(p, base, self.user) for p in rows],
        })

    def _api_messages_list(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        convs = db.query("SELECT * FROM conversations WHERE user_a=%s OR user_b=%s ORDER BY last_message_at DESC, id DESC LIMIT 150", (uid, uid))
        base = self._api_base()
        items, requests = [], []
        for c in convs:
            status = c.get("conv_status") or "inbox"
            if status == "declined":
                continue
            oid = int(c["user_b"]) if int(c["user_a"]) == uid else int(c["user_a"])
            if social_extra.has_blocked(uid, oid):
                continue
            other = db.one("SELECT id, username, display_name, avatar, bio, role, is_ai FROM users WHERE id=%s", (oid,))
            if not other:
                continue
            last = db.one("SELECT * FROM messages WHERE conversation_id=%s ORDER BY id DESC LIMIT 1", (c["id"],))
            unread = int(db.scalar("SELECT COUNT(*) FROM messages WHERE conversation_id=%s AND recipient_id=%s AND read_at IS NULL", (c["id"], uid)) or 0)
            item = {
                "user": _user_dict(other),
                "conv_status": status,
                "requested_by_me": status == "request" and int(c.get("request_by") or 0) == uid,
                "last_message": social_extra.message_preview(last),
                "last_message_raw": str(last.get("content") or "") if last else "",
                "last_from_me": bool(last and int(last["sender_id"]) == uid),
                "last_at": _iso(last.get("created_at") if last else c.get("last_message_at")),
                "unread": unread if status == "inbox" else 0,
                "last_media_type": (last.get("media_type") or "") if last else "",
                "last_media_url": (base + last.get("media_url")) if (last and str(last.get("media_url") or "").startswith("/")) else str((last or {}).get("media_url") or ""),
            }
            if status == "request" and int(c.get("request_by") or 0) != uid:
                requests.append(item)
            else:
                items.append(item)
        self._api_ok({"items": items, "requests": requests, "unread_requests": len(requests)})

    def _api_message_thread(self, username: str) -> None:
        u = self._api_require_user()
        if not u:
            return
        other = db.one("SELECT id, username, display_name, avatar, bio, role, is_ai FROM users WHERE username=%s", (username,))
        if not other:
            return self._api_err("not_found", "用户不存在", 404)
        uid, oid = int(u["id"]), int(other["id"])
        if uid == oid:
            return self._api_err("bad_request", "不能给自己发私信", 400)
        if social_extra.is_blocked_between(uid, oid):
            return self._api_err("blocked", "你们之间存在拉黑关系，无法私信", 403)
        conv = social_extra.find_conversation(uid, oid)
        base = self._api_base()
        msgs = []
        status = "inbox"
        requested_by_me = False
        if conv:
            status = conv.get("conv_status") or "inbox"
            requested_by_me = status == "request" and int(conv.get("request_by") or 0) == uid
            rows = db.query("SELECT * FROM messages WHERE conversation_id=%s ORDER BY id ASC LIMIT 300", (conv["id"],))
            if status == "inbox":
                db.execute("UPDATE messages SET read_at=NOW() WHERE conversation_id=%s AND recipient_id=%s AND read_at IS NULL", (conv["id"], uid))
            msgs = [{
                "id": int(m["id"]), "mine": int(m["sender_id"]) == uid,
                "content": m.get("content") or "",
                "media_url": (base + m["media_url"]) if str(m.get("media_url") or "").startswith("/") else (m.get("media_url") or ""),
                "media_type": m.get("media_type") or "",
                "media_name": m.get("media_name") or "",
                "created_at": _iso(m.get("created_at")), "read": bool(m.get("read_at")),
            } for m in rows]
        can_send = not (status == "request" and not requested_by_me) and status != "declined"
        self._api_ok({"user": _user_dict(other), "messages": msgs, "conv_status": status,
                      "requested_by_me": requested_by_me, "can_send": can_send,
                      "is_request_for_me": status == "request" and not requested_by_me,
                      "declined": status == "declined"})

    def _api_update_manifest(self, platform: str) -> None:
        import releases
        data = releases.load(platform)
        if not data:
            return self._api_err("no_release", "该平台还没有发布版本", 404)
        base = self._api_base()
        data = dict(data)
        if str(data.get("url") or "").startswith("/"):
            data["url"] = base + data["url"]
        for k in ("alt_url", "jar_url", "zip_url"):
            if str(data.get(k) or "").startswith("/"):
                data[k] = base + data[k]
        self._api_ok(data)

    def _api_ai_authors(self) -> None:
        from routes_social import _ai_maybe_launch
        try:
            _ai_maybe_launch()
        except Exception:
            pass
        uid = int(self.user["id"]) if self.user else 0
        rows = db.query(
            """SELECT a.*, u.username, u.display_name, u.avatar, u.bio,
                      (SELECT COUNT(*) FROM follows f WHERE f.following_id=u.id) AS followers_count,
                      EXISTS(SELECT 1 FROM follows f WHERE f.follower_id=%s AND f.following_id=u.id) AS is_following
               FROM ai_authors a JOIN users u ON u.id=a.user_id ORDER BY a.is_builtin DESC, a.id ASC""", (uid,))
        items = []
        for a in rows:
            items.append({
                "id": int(a["id"]), "user": _user_dict({"id": a.get("user_id"), "username": a.get("username"), "display_name": a.get("display_name"), "avatar": a.get("avatar"), "bio": a.get("bio"), "role": "ai", "is_ai": 1}) | {"is_following": bool(int(a.get("is_following") or 0))},
                "name": a.get("name") or a.get("display_name") or a.get("username") or "",
                "persona": a.get("persona") or "", "provider": a.get("provider") or "ollama",
                "base_url": a.get("base_url") or "", "model": a.get("model") or "",
                "category_id": int(a.get("category_id") or 0),
                "interval_hours": int(a.get("interval_hours") or 12),
                "enabled": bool(int(a.get("enabled") or 0)), "is_builtin": bool(int(a.get("is_builtin") or 0)),
                "auto_publish": bool(int(a.get("auto_publish") or 0)),
                "video_enabled": bool(int(a.get("video_enabled") or 0)), "video_every": int(a.get("video_every") or 3),
                "owner_id": int(a.get("owner_id") or 0),
                "can_manage": bool(self.user and (self.user.get("role") == "admin" or int(a.get("owner_id") or 0) == int(self.user["id"]))),
                "has_api_key": bool(str(a.get("api_key") or "").strip()),
                "last_error": a.get("last_error") or "",
                "last_run_at": _iso(a.get("last_run_at")), "next_run_at": _iso(a.get("next_run_at")),
                "followers_count": int(a.get("followers_count") or 0), "is_following": bool(int(a.get("is_following") or 0)),
            })
        self._api_ok({"items": items})

    def _api_ai_author_options(self) -> None:
        cats = db.query("SELECT id, name, slug FROM categories ORDER BY sort_order ASC, id ASC")
        try:
            models = moderation.list_ollama_models()
        except Exception:
            models = []
        preferred = "jaahas/qwen3.5-uncensored:2b"
        if preferred not in models:
            if models:
                preferred = models[0]
            else:
                preferred = db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b")
        self._api_ok({
            "categories": [{"id": int(c["id"]), "name": c["name"], "slug": c.get("slug") or ""} for c in cats],
            "models": models,
            "defaults": {
                "provider": "ollama",
                "base_url": db.CONFIG.get("ollama_url", "http://127.0.0.1:11434"),
                "model": preferred,
                "interval_hours": 12,
                "auto_publish": True,
                "video_enabled": True,
                "video_every": 3,
                "enabled": True,
            },
        })

    def _api_ai_author_save(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        aid_raw = (self._get("id") or "").strip()
        is_edit = aid_raw.isdigit() and int(aid_raw) > 0
        old = None
        if is_edit:
            old = db.one("SELECT * FROM ai_authors WHERE id=%s", (int(aid_raw),))
            if not old:
                return self._api_err("not_found", "AI 作家不存在", 404)
            if not (u.get("role") == "admin" or int(old.get("owner_id") or 0) == uid):
                return self._api_err("forbidden", "只能编辑自己创建的 AI 作家", 403)
            if int(old.get("is_builtin") or 0) and u.get("role") != "admin":
                return self._api_err("forbidden", "内置 AI 作家只能由管理员调整", 403)
        def pick(key: str, fallback: str = "") -> str:
            vals = self.fields.get(key)
            if vals:
                return str(vals[-1]).strip()
            if self.json_data and key in self.json_data and not isinstance(self.json_data[key], (dict, list)):
                return str(self.json_data[key]).strip()
            return fallback
        base = old or {}
        name = pick("name", str(base.get("name") or "")).strip()
        if not is_edit and int(base.get("is_builtin") or 0):
            name = str(base.get("name") or name)
        if len(name) < 2 or len(name) > 20:
            return self._api_err("bad_name", "显示名称需要 2–20 个字", 400)
        persona = pick("persona", str(base.get("persona") or "")).strip()
        if not persona:
            persona = "专注原创虚构故事的作者，写人写事不受固定人设束缚，文字自然、有画面感。"
        if len(persona) > 1500:
            return self._api_err("bad_persona", "人设最多 1500 字", 400)
        provider = pick("provider", str(base.get("provider") or "ollama")).lower()
        if provider not in ("ollama", "openai"):
            provider = "ollama"
        base_url = pick("base_url", str(base.get("base_url") or "")).rstrip("/")
        if not base_url:
            base_url = db.CONFIG.get("ollama_url", "http://127.0.0.1:11434") if provider == "ollama" else "https://api.openai.com/v1"
        if not base_url.startswith(("http://", "https://")):
            return self._api_err("bad_url", "接口地址需要以 http:// 或 https:// 开头", 400)
        model = pick("model", str(base.get("model") or "")).strip()
        if not model or len(model) > 120:
            return self._api_err("bad_model", "请填写正确的模型名称", 400)
        api_key = pick("api_key", "").strip()
        clear_key = pick("clear_key", "0").lower() in ("1", "true", "on", "yes")
        existing_key = str(base.get("api_key") or "")
        if provider == "openai" and not api_key and not (existing_key and not clear_key):
            return self._api_err("need_key", "OpenAI 兼容接口需要填写 API Key", 400)
        cat_raw = pick("category_id", str(base.get("category_id") or "")).strip()
        category_id = None
        if cat_raw.isdigit():
            row = db.one("SELECT id FROM categories WHERE id=%s", (int(cat_raw),))
            if row:
                category_id = int(row["id"])
        def int_pick(key: str, fallback: int, lo: int, hi: int) -> int:
            raw = pick(key, str(fallback))
            try:
                return max(lo, min(hi, int(float(raw))))
            except Exception:
                return fallback
        interval = int_pick("interval_hours", int(base.get("interval_hours") or 12), 1, 168)
        video_every = int_pick("video_every", int(base.get("video_every") or 3), 1, 20)
        def flag_pick(key: str, fallback: int) -> int:
            raw = pick(key, str(fallback)).lower()
            return 1 if raw in ("1", "true", "on", "yes") else 0
        auto_pub = flag_pick("auto_publish", int(base.get("auto_publish") if base else 1))
        video_enabled = flag_pick("video_enabled", int(base.get("video_enabled") if base else 1))
        enabled = flag_pick("enabled", int(base.get("enabled") if base else 1))
        try:
            if is_edit:
                aid = int(old["id"])
                if int(old.get("is_builtin") or 0):
                    name = str(old.get("display_name") or old.get("name") or name) if u.get("role") == "admin" else str(old.get("name") or name)
                    # 内置作家沿用注册时显示名，避免与 users.display_name 不一致
                    display_row = db.one("SELECT display_name FROM users WHERE id=%s", (int(old["user_id"]),))
                    if display_row and display_row.get("display_name"):
                        name = str(display_row["display_name"])
                db.execute("UPDATE users SET display_name=%s, bio=%s WHERE id=%s", (name, persona[:160], int(old["user_id"])))
                if api_key:
                    db.execute("UPDATE ai_authors SET api_key=%s WHERE id=%s", (api_key, aid))
                elif clear_key:
                    db.execute("UPDATE ai_authors SET api_key='' WHERE id=%s", (aid,))
                db.execute(
                    """UPDATE ai_authors SET name=%s, persona=%s, provider=%s, base_url=%s, model=%s, category_id=%s,
                           auto_publish=%s, video_enabled=%s, video_every=%s, enabled=%s, interval_hours=%s, last_error='',
                           next_run_at=DATE_ADD(NOW(), INTERVAL %s HOUR) WHERE id=%s""",
                    (name, persona, provider, base_url, model, category_id, auto_pub, video_enabled,
                     video_every, enabled, interval, interval, aid),
                )
                return self._api_ok({"id": aid, "message": f"「{name}」的配置已更新"})
            username = pick("username", "").lower()
            if username:
                if not re.fullmatch(r"[a-z0-9_]{3,20}", username):
                    return self._api_err("bad_username", "账号 ID 只能用 3–20 位小写字母、数字和下划线", 400)
                if db.one("SELECT id FROM users WHERE username=%s", (username,)):
                    return self._api_err("username_taken", f"账号 ID @{username} 已经被占用了", 409)
            else:
                for _ in range(12):
                    cand = "ai_" + secrets.token_hex(3)
                    if not db.one("SELECT id FROM users WHERE username=%s", (cand,)):
                        username = cand
                        break
            pwd_hash = authlib.hash_password(secrets.token_urlsafe(24))
            uid_new = int(db.execute(
                """INSERT INTO users (username, email, password_hash, display_name, bio, avatar, banner, is_ai, role, status, theme)
                   VALUES (%s,%s,%s,%s,%s,'','',1,'user','active','')""",
                (username, f"{username}@ai.local", pwd_hash, name, persona[:160]),
            ))
            aid = int(db.execute(
                """INSERT INTO ai_authors (user_id, owner_id, name, persona, provider, base_url, api_key, model, category_id,
                                           auto_publish, video_enabled, video_every, enabled, interval_hours, next_run_at, is_builtin)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,DATE_ADD(NOW(), INTERVAL %s HOUR),0)""",
                (uid_new, uid, name, persona, provider, base_url, api_key, model, category_id,
                 auto_pub, video_enabled, video_every, enabled, interval, interval),
            ))
        except Exception as exc:  # noqa: BLE001
            return self._api_err("save_failed", f"保存失败：{exc}", 500)
        self._api_ok({"id": aid, "message": f"AI 作家「{name}」创建好了"})

    def _api_ai_author_delete(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        aid_raw = (self._get("id") or "").strip()
        if not aid_raw.isdigit():
            return self._api_err("bad_request", "缺少 AI 作家 id", 400)
        author = db.one("SELECT * FROM ai_authors WHERE id=%s", (int(aid_raw),))
        if not author:
            return self._api_err("not_found", "AI 作家不存在", 404)
        if not (u.get("role") == "admin" or int(author.get("owner_id") or 0) == int(u["id"])):
            return self._api_err("forbidden", "只能删除自己创建的 AI 作家", 403)
        if int(author.get("is_builtin") or 0):
            return self._api_err("forbidden", "平台内置的 AI 作家不能删除，可以编辑配置把它停用", 403)
        db.execute("DELETE FROM ai_authors WHERE id=%s", (int(author["id"]),))
        db.execute("UPDATE users SET status='disabled', is_ai=0 WHERE id=%s", (int(author["user_id"]),))
        self._api_ok({"message": "AI 作家已删除，已发布的帖子仍然保留"})

    def _api_pulse(self) -> None:
        snap = _json_load(SNAPSHOT_PATH)
        if not snap:
            return self._api_err("warming_up", "首份快照正在生成", 503)
        brief = snap.get("briefing") or {}
        w = snap.get("weather") or {}
        cats = []
        for key, c in (snap.get("categories") or {}).items():
            cats.append({
                "key": key, "title": c.get("title") or key, "en": c.get("en") or "", "icon": c.get("icon") or "",
                "color": c.get("color") or "", "note": c.get("note") or "",
                "items": [{"id": it.get("id") or "", "title": it.get("title") or "", "summary": it.get("summary") or "", "note": it.get("note") or "", "url": it.get("url") or "", "source": it.get("source") or "", "time": it.get("time_label") or "", "heat": it.get("heat") or ""} for it in (c.get("items") or [])],
            })
        hotlists = [{
            "id": h.get("id") or "", "name": h.get("name") or "", "color": h.get("color") or "",
            "items": [{"rank": int(it.get("rank") or 0), "title": it.get("title") or "", "heat": it.get("heat") or "", "extra": it.get("extra") or "", "url": it.get("url") or "", "ai_comment": it.get("ai_comment") or "", "summary": it.get("summary") or ""} for it in (h.get("items") or [])],
        } for h in (snap.get("hotlists") or [])]
        self._api_ok({
            "date": snap.get("date") or "", "date_cn": snap.get("date_cn") or "", "weekday": snap.get("weekday") or "",
            "generated_at": snap.get("generated_at") or "",
            "briefing": {"headline": brief.get("headline") or "", "summary": brief.get("summary") or "", "highlights": brief.get("highlights") or []},
            "weather": {"city": w.get("city") or "", "current": w.get("current") or {}, "today": w.get("today") or {}, "air": w.get("air") or snap.get("air") or {}, "advice": w.get("advice") or ""},
            "hotlists": hotlists, "categories": cats,
            "markets": snap.get("markets") or {}, "on_this_day": snap.get("on_this_day") or [], "quote": snap.get("quote") or {},
            "meta": snap.get("meta") or {},
        })

    def _api_pulse_read(self) -> None:
        aid = (self._api_q("id", "") or "").strip()
        if not aid:
            return self._api_err("bad_request", "缺少 id", 400)
        from routes_social import _read_pulse_snapshot, _all_pulse_articles, _fetch_fulltext
        snap = _read_pulse_snapshot()
        if not snap:
            return self._api_err("warming_up", "热点快照不存在", 503)
        art = next((a for a in _all_pulse_articles(snap) if str(a.get("id")) == str(aid)), None)
        if not art:
            return self._api_err("not_found", "这条热点已被每日刷新清理", 404)
        snap_date = str(snap.get("date") or "")
        paragraphs, err = _fetch_fulltext(art.get("url") or "", f"art-{aid}", snap_date)
        self._api_ok({
            "id": aid, "title": art.get("raw_title") or art.get("title") or "", "summary": art.get("summary") or "",
            "note": art.get("note") or "", "url": art.get("url") or "", "source": art.get("source") or "",
            "time": art.get("time_label") or "", "category": art.get("_category_title") or "",
            "paragraphs": paragraphs, "fetch_error": err,
        })

    # ------------------------------------------------------------------ POST
    def _api_post(self, sub: str) -> None:
        path = "/" + sub.strip("/")
        if path == "/client-error":
            try:
                data = self.json_data or {}
                if not isinstance(data, dict):
                    data = {"raw": str(data)}
                logs = ROOT / "logs"
                logs.mkdir(parents=True, exist_ok=True)
                entry = {
                    "time": datetime.now().isoformat(timespec="seconds"),
                    "version": str(data.get("version") or "")[:40],
                    "device": str(data.get("device") or "")[:200],
                    "phase": str(data.get("phase") or "")[:80],
                    "stack": str(data.get("stack") or "")[:12000],
                }
                with open(logs / "client_crash.log", "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except Exception:
                pass
            return self._api_ok({"received": True})
        if path == "/login":
            return self._api_login()
        if path == "/register":
            return self._api_register()
        if path == "/verify/check":
            return self._api_verify_check()
        if path == "/logout":
            if self.session_token:
                db.execute("DELETE FROM sessions WHERE token=%s", (self.session_token,))
            self._clear_cookie()
            return self._api_ok({"message": "已退出"})
        if path == "/posts":
            return self._api_create_post()
        if path == "/messages":
            return self._api_send_message()
        if path == "/mutes/words":
            return self._api_muted_word(add=True)
        if path == "/mutes/words/delete":
            return self._api_muted_word(add=False)
        if path == "/ai/generate" or path == "/ai/video":
            return self._api_ai_generate()
        if path == "/ai/author/save":
            return self._api_ai_author_save()
        if path == "/ai/author/delete":
            return self._api_ai_author_delete()
        if path == "/me/profile":
            return self._api_update_profile()
        if path == "/me/password":
            return self._api_change_password()
        if path == "/me/realname":
            return self._api_realname_submit()
        if path == "/me/avatar":
            return self._api_update_avatar()
        if path == "/ai/chat":
            return self._api_ai_chat()
        if path == "/ai/chat/publish":
            return self._api_ai_chat_publish()
        m = re.fullmatch(r"/posts/([^/]+)/(like|heart|repost|bookmark)", path)
        if m:
            action = m.group(2)
            if action in ("like", "heart"):
                return self._post_like(m.group(1))
            if action == "repost":
                return self._post_repost(m.group(1))
            return self._post_bookmark(m.group(1))
        m = re.fullmatch(r"/posts/([^/]+)/comments", path)
        if m:
            return self._api_add_comment(m.group(1))
        m = re.fullmatch(r"/users/([^/]+)/follow", path)
        if m:
            return self._post_follow(m.group(1))
        m = re.fullmatch(r"/users/([^/]+)/(block|mute)", path)
        if m:
            return self._api_user_relation(m.group(1), m.group(2))
        m = re.fullmatch(r"/posts/([^/]+)/vote", path) or re.fullmatch(r"/polls/([^/]+)/vote", path)
        if m:
            return self._api_poll_vote(m.group(1))
        m = re.fullmatch(r"/posts/([^/]+)/edit", path)
        if m:
            return self._api_edit_post(m.group(1))
        m = re.fullmatch(r"/messages/([^/]+)/(accept|reject)", path)
        if m:
            return self._api_message_request(m.group(1), m.group(2))
        m = re.fullmatch(r"/admin/posts/(\d+)/(approve|reject|publish|pin|unpin|delete|ai-retry|ai_retry)", path)
        if m:
            act = m.group(2).replace("_", "-")
            if act == "ai-retry":
                return self._api_admin_ai_retry(int(m.group(1)))
            return self._api_admin_post_action(int(m.group(1)), act)
        m = re.fullmatch(r"/admin/comments/(\d+)/(approve|reject|delete)", path)
        if m:
            return self._api_admin_comment_action(int(m.group(1)), m.group(2))
        m = re.fullmatch(r"/admin/users/(\d+)/(role|status)", path)
        if m:
            return self._api_admin_user_action(int(m.group(1)), m.group(2))
        if path == "/admin/settings":
            return self._api_admin_settings_post()
        return self._api_err("not_found", "接口不存在", 404)

    # ------------------------------------------------------------------ human verification & realname
    def _api_verify_status(self) -> None:
        info = human_verify.verify_info(self)
        self._api_ok({"enabled": info["human_verify"], "verified": info["human_ok"], "expires_at": info["expires_at"], "mode": info.get("mode", "fingerprint")})

    def _api_verify_challenge(self) -> None:
        if not human_verify.enabled():
            return self._api_ok({"enabled": False, "verified": True, "mode": "fingerprint"})
        ch = human_verify.issue_challenge(human_verify.client_ip(self))
        if not ch:
            return self._api_err("rate_limited", "请求过于频繁，请稍后再试", 429)
        self._api_ok({"enabled": True, "verified": human_verify.is_verified(self), "mode": "fingerprint", **ch})

    def _api_verify_check(self) -> None:
        cid = (self._get("id") or self._get("nonce") or "").strip()
        payload = dict(self.json_data or {})
        ok, token_or_err, msg = human_verify.check_verification(cid, payload, human_verify.client_ip(self))
        if not ok:
            status = 429 if token_or_err == "rate_limited" else 400
            return self._api_err(token_or_err, msg, status)
        self._extra_cookies = [human_verify.cookie_header(token_or_err)]
        self._api_ok({"token": token_or_err, "expires_at": int(msg), "message": "设备检测通过"})

    def _api_realname_get(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        req = realname.latest_request(int(u["id"]))
        st = realname.status_of(u)
        item = None
        if req:
            item = {
                "id": int(req["id"]), "real_name": req.get("real_name") or "", "contact": req.get("contact") or "",
                "note": req.get("note") or "", "status": req.get("status") or "pending",
                "admin_note": req.get("admin_note") or "",
                "created_at": _iso(req.get("created_at")), "reviewed_at": _iso(req.get("reviewed_at")),
            }
        self._api_ok({
            "status": st, "label": realname.STATUS_LABELS.get(st, st),
            "is_verified": realname.is_verified(u), "request": item,
        })

    def _api_realname_submit(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        ok, msg = realname.submit_request(int(u["id"]), self._get("real_name"), self._get("contact"), self._get("note"))
        if not ok:
            return self._api_err("realname_error", msg, 400)
        uname = u.get("display_name") or u.get("username") or ""
        self._notify_admins(int(u["id"]), "audit", f"{uname} 提交了实名认证申请，等待站长审核", "/admin/realname")
        fresh = db.one("SELECT * FROM users WHERE id=%s", (int(u["id"]),))
        req = realname.latest_request(int(u["id"]))
        if fresh is not None:
            fresh["_csrf"] = u.get("_csrf") or ""
        self._api_ok({
            "status": realname.status_of(fresh or u), "label": realname.STATUS_LABELS.get(realname.status_of(fresh or u), ""),
            "message": msg, "user": _user_dict(fresh or {}, private=True),
            "request": {
                "real_name": (req or {}).get("real_name") or "", "contact": (req or {}).get("contact") or "",
                "note": (req or {}).get("note") or "", "status": (req or {}).get("status") or "pending",
                "created_at": _iso((req or {}).get("created_at")),
            } if req else None,
        })

    def _api_login(self) -> None:
        identifier = (self._get("identifier") or self._get("username") or "").strip()
        password = self._get("password") or ""
        if not identifier or not password:
            return self._api_err("bad_request", "请填写用户名/邮箱和密码", 400)
        row = db.one("SELECT * FROM users WHERE username=%s OR email=%s LIMIT 1", (identifier, identifier))
        if not row or not authlib.verify_password(password, row.get("password_hash", "")):
            return self._api_err("invalid_credentials", "用户名、邮箱或密码不正确", 401)
        if row.get("status") != "active":
            return self._api_err("account_disabled", "该账号已被限制登录", 403)
        from core import create_session
        token, csrf = create_session(int(row["id"]), self.client_address[0] if self.client_address else "", self.headers.get("User-Agent", ""))
        db.execute("UPDATE users SET last_login_at=NOW() WHERE id=%s", (row["id"],))
        self._set_cookie(token)
        self._refresh_user()
        self.user = db.one("SELECT * FROM users WHERE id=%s", (row["id"],)) if not self.user else self.user
        if self.user is not None:
            self.user["_csrf"] = csrf
            m, n = webui.unread_counts(int(row["id"]))
            self.user["_unread_messages"] = m
            self.user["_unread_notifications"] = n
            self.user["_csrf"] = csrf
        self._api_ok({"token": token, "csrf": csrf, "user": _user_dict(self.user or row, private=True)})

    def _api_register(self) -> None:
        if db.setting("allow_register", "1") != "1":
            return self._api_err("register_closed", "注册通道已关闭", 403)
        username = (self._get("username") or "").strip()
        email = (self._get("email") or "").strip().lower()
        display = (self._get("display_name") or "").strip()
        password = self._get("password") or ""
        password2 = self._get("password2", password)
        if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
            return self._api_err("bad_username", "用户名需为 3–20 位字母、数字或下划线", 400)
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 120:
            return self._api_err("bad_email", "请输入有效的邮箱地址", 400)
        if not display or len(display) > 30:
            return self._api_err("bad_display_name", "显示名不能为空，且不超过 30 个字", 400)
        problem = authlib.password_problem(password)
        if problem:
            return self._api_err("weak_password", problem, 400)
        if password != password2:
            return self._api_err("password_mismatch", "两次输入的密码不一致", 400)
        if db.one("SELECT id FROM users WHERE username=%s", (username,)):
            return self._api_err("username_taken", "这个用户名已经被注册了", 409)
        if db.one("SELECT id FROM users WHERE email=%s", (email,)):
            return self._api_err("email_taken", "这个邮箱已经注册过账号", 409)
        uid = int(db.execute(
            "INSERT INTO users (username, email, password_hash, display_name, bio, role, status) VALUES (%s,%s,%s,%s,'','user','active')",
            (username, email, authlib.hash_password(password), display)))
        self._notify(uid, None, "system", f"{display}，欢迎来到琮盉！先写篇文章或去今日热点看看吧。", "/write")
        from core import create_session
        token, csrf = create_session(uid, self.client_address[0] if self.client_address else "", self.headers.get("User-Agent", ""))
        db.execute("UPDATE users SET last_login_at=NOW() WHERE id=%s", (uid,))
        self._set_cookie(token)
        row = db.one("SELECT * FROM users WHERE id=%s", (uid,))
        row["_csrf"] = csrf
        row["_unread_messages"] = 0
        row["_unread_notifications"] = 1
        self._api_ok({"token": token, "csrf": csrf, "user": _user_dict(row, private=True)})

    def _api_create_post(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        content = (self._get("content") or "").strip()
        if len(content) < 2:
            return self._api_err("too_short", "至少写 2 个字再发", 400)
        if len(content) > 1000:
            return self._api_err("too_long", "短帖最多 1000 个字，长的请用网页端写文章", 400)
        action = (self._get("action") or "submit").strip().lower()
        if action not in ("draft", "submit", "schedule"):
            action = "submit"
        if u.get("role") != "admin":
            action = "draft" if action == "draft" else action
        sensitive = 1 if str(self._get("sensitive", "")).strip().lower() in ("1", "true", "on", "yes") else 0
        reply_policy = social_extra.normalize_reply_policy(self._get("reply_policy", "everyone"))
        raw_poll = self._getlist("poll_option") or self._getlist("poll_options")
        poll_days_raw = (self._get("poll_days", "3") or "3").strip()
        poll_days = int(poll_days_raw) if poll_days_raw.isdigit() else 3
        sched_raw = (self._get("scheduled_at") or "").strip()
        poll_json = None
        poll_ends_at = None
        if any(str(x or "").strip() for x in raw_poll):
            try:
                poll_json, poll_ends_at = social_extra.build_poll(raw_poll, poll_days)
            except ValueError as exc:
                return self._api_err("bad_poll", str(exc), 400)
        sched_dt = social_extra.parse_schedule_input(sched_raw) if sched_raw else None
        if action == "schedule":
            if not sched_dt:
                return self._api_err("bad_schedule", "定时发布时间格式无效", 400)
            now_c = datetime.now()
            if sched_dt <= now_c + timedelta(seconds=60):
                return self._api_err("bad_schedule", "定时发布时间需要晚于当前时间至少 1 分钟", 400)
            if sched_dt > now_c + timedelta(days=45):
                return self._api_err("bad_schedule", "定时发布时间最多支持 45 天内", 400)
        saved_cover = None
        saved_media = None
        try:
            cf = [f for f in self._file("cover") if f.get("filename") and f.get("data")]
            if cf:
                saved_cover = media.save_cover(cf[0]["data"], cf[0]["filename"])
            mf = [f for f in self._file("media") if f.get("filename") and f.get("data")]
            if mf:
                saved_media = media.save_post_media(mf[0]["data"], mf[0]["filename"])
        except ValueError as exc:
            if saved_cover:
                media.remove_upload(saved_cover["url"], "covers")
            return self._api_err("bad_media", str(exc), 400)
        except Exception as exc:  # noqa: BLE001
            if saved_cover:
                media.remove_upload(saved_cover["url"], "covers")
            return self._api_err("bad_media", f"媒体保存失败：{exc}", 400)
        quote_id = (self._get("quote_id") or "").strip()
        quote = None
        if quote_id.isdigit():
            quote = db.one("SELECT id, user_id, slug, title FROM posts WHERE id=%s AND status='published'", (int(quote_id),))
            if quote and social_extra.is_blocked_between(int(u["id"]), int(quote["user_id"])):
                quote = None
        title_src = re.sub(r"#([^#\s<>]{1,20})#?", "", content)
        title_src = re.sub(r"\s+", " ", title_src).strip()
        title = (title_src[:30] or ("引用转发" if quote else "一条新动态")).strip(" ，。,.") or "一条新动态"
        excerpt = re.sub(r"\s+", " ", content)[:160]
        status, review_status, review_note = "published", "manual_pass", "管理员直接发布"
        if action == "draft":
            status, review_status, review_note = "draft", "none", ""
        elif u.get("role") != "admin":
            mod = moderation.moderate_post(title, content)
            review_status, review_note = mod["review_status"], mod["review_note"]
            if mod["decision"] == "flag":
                status = "pending"
            else:
                status = "published"
                if mod["is_sensitive"]:
                    sensitive = 1
            if action == "schedule" and status == "published":
                status = "scheduled"
                review_note = (review_note + " · 定时发布").strip(" ·")
            elif action == "schedule" and status == "pending":
                review_note = (review_note + "（定时发布未生效：需先通过人工复核）").strip()
        elif action == "schedule":
            status, review_status, review_note = "scheduled", "manual_pass", "管理员直接发布 · 定时发布"
        base = webui.slugify_title(title)[:48] or "post"
        slug = f"{base}-{secrets.token_hex(2)}"
        n = 2
        while db.one("SELECT id FROM posts WHERE slug=%s", (slug,)):
            slug = f"{base[:46]}-{n}"
            n += 1
        now = datetime.now()
        try:
            pid = int(db.execute(
                """INSERT INTO posts (user_id, category_id, title, slug, excerpt, content, cover, media_url, media_type,
                                      poll_json, poll_ends_at, reply_policy, scheduled_at, status, review_status, review_note,
                                      is_pinned, allow_comments, kind, quote_post_id, is_sensitive, created_at, updated_at, published_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,1,%s,%s,%s,NOW(),NOW(),%s)""",
                (u["id"], None, title[:120], slug, excerpt, content,
                 saved_cover["url"] if saved_cover else "", saved_media["url"] if saved_media else "",
                 saved_media["type"] if saved_media else "", poll_json, poll_ends_at, reply_policy,
                 sched_dt if action == "schedule" else None, status, review_status, review_note[:480],
                 "quote" if quote else "short", int(quote["id"]) if quote else None, sensitive,
                 now if status == "published" else None)))
        except Exception as exc:  # noqa: BLE001
            if saved_cover:
                media.remove_upload(saved_cover["url"], "covers")
            if saved_media:
                media.remove_upload(saved_media["url"], "media")
            return self._api_err("server_error", f"发布失败：{exc}", 500)
        try:
            import ai_writer
            tags = ai_writer.extract_hashtags(content)
            if tags:
                self._save_tags_x(pid, tags)
        except Exception:
            pass
        if saved_cover or saved_media:
            try:
                import moderation_vision
                moderation_vision.enqueue_post(pid)
            except Exception:
                pass
        url = webui.post_url(slug)
        if status == "published":
            if quote and int(quote["user_id"]) != int(u["id"]):
                self._notify(int(quote["user_id"]), int(u["id"]), "quote", f"{u.get('display_name') or u['username']} 引用转发了你的帖子", url)
            try:
                self._notify_mentions(content, int(u["id"]), url)
            except Exception:
                pass
        elif status == "pending":
            self._notify_admins(int(u["id"]), "audit", f"有一条新帖等待人工复核：《{title}》", "/admin/posts?status=pending")
            try: moderation_flow.schedule_retry_if_needed(pid)
            except Exception: pass
        row = db.one(self._api_select() + "WHERE p.id=%s", (int(u["id"]), int(u["id"]), int(u["id"]), pid))
        self._api_ok({"post": _post_dict(row, self._api_base(), self.user, reveal=True), "status": status,
                      "review_note": review_note, "scheduled_at": _iso(sched_dt) if status == "scheduled" else ""})

    def _api_add_comment(self, slug: str) -> None:
        u = self._api_require_user()
        if not u:
            return
        post = db.one("SELECT * FROM posts WHERE slug=%s", (slug,))
        if not post or post.get("status") != "published":
            return self._api_err("not_found", "帖子不存在或不可评论", 404)
        if db.setting("allow_comment", "1") != "1" or not post.get("allow_comments"):
            return self._api_err("comments_closed", "本文评论已关闭", 403)
        if social_extra.is_blocked_between(int(u["id"]), int(post.get("user_id") or 0)):
            return self._api_err("blocked", "你们之间存在拉黑关系，无法评论", 403)
        if not social_extra.can_reply(post, u):
            return self._api_err("reply_not_allowed", "作者设置了回复权限，你暂时不能评论", 403)
        if int(post.get("is_sensitive") or 0) and not realname.is_verified(u):
            return self._api_err("realname_required", "这是敏感内容，完成实名认证后才能评论", 403)
        content = (self._get("content") or "").strip()
        if len(content) < 2:
            return self._api_err("too_short", "评论至少写 2 个字", 400)
        if len(content) > 1000:
            return self._api_err("too_long", "评论不能超过 1000 字", 400)
        import time as _time
        try:
            review = moderation.ai_review("comment", "", content)
        except Exception:
            review = {"decision": "flag", "reason": "AI 审核异常，已转人工复核", "source": "error"}
        passed = review.get("decision") == "pass"
        if passed and db.setting("comment_need_review", "0") == "1":
            passed = False
            review["reason"] = (str(review.get("reason") or "AI 审核通过") + "（站点设置：评论需人工复核）")[:200]
        status = "approved" if passed else "pending"
        note = f"{review.get('reason', '')} [{review.get('source', '')}]"[:240]
        parent_id = None
        raw_parent = (self._get("parent_id") or "").strip()
        if raw_parent.isdigit():
            parent = db.one("SELECT id FROM comments WHERE id=%s AND post_id=%s AND status='approved'", (int(raw_parent), post["id"]))
            if parent:
                parent_id = int(parent["id"])
        cid = int(db.execute(
            "INSERT INTO comments (post_id, user_id, parent_id, content, status, review_note) VALUES (%s,%s,%s,%s,%s,%s)",
            (post["id"], u["id"], parent_id, content, status, note)))
        uname = u.get("display_name") or u["username"]
        url = f"{webui.post_url(slug)}#comment-{cid}"
        if passed:
            if int(post["user_id"]) != int(u["id"]):
                self._notify(int(post["user_id"]), int(u["id"]), "comment", f"{uname} 评论了你的帖子《{post['title']}》", url)
            try:
                self._notify_mentions(content, int(u["id"]), url, {int(post["user_id"])})
            except Exception:
                pass
        else:
            self._notify_admins(int(u["id"]), "audit", f"有一条评论被 AI 标记，等待人工复核：《{post['title']}》", "/admin/comments?status=pending")
        self._api_ok({"comment": {"id": cid, "content": content, "status": status, "review_note": note, "created_at": datetime.now().isoformat(timespec="seconds"), "author": _user_dict(u)}, "approved": passed})

    def _api_send_message(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        username = (self._get("username") or "").strip()
        content = (self._get("content") or "").strip()
        other = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not other:
            return self._api_err("not_found", "用户不存在", 404)
        media_info = None
        files = [f for f in self._file("media") if f.get("filename") and f.get("data")]
        if files:
            try:
                media_info = media.save_dm_media(files[0]["data"], files[0]["filename"])
            except ValueError as exc:
                return self._api_err("bad_media", str(exc), 400)
        if len(content) > 1000:
            return self._api_err("too_long", "单条消息不能超过 1000 字", 400)
        try:
            res = social_extra.send_message(u, other, content, media_info)
        except ValueError as exc:
            return self._api_err("bad_request", str(exc), 400)
        preview = ("[媒体] " + content) if (media_info and content) else ("[媒体]" if media_info else content)
        self._notify(int(other["id"]), int(u["id"]), "message", f"{u.get('display_name') or u['username']} 给你发了一条私信：{preview[:40]}", f"/messages/{u['username']}")
        base = self._api_base()
        item = {"id": int(res["id"]), "mine": True, "content": content,
                "media_url": (base + res["media_url"]) if str(res.get("media_url") or "").startswith("/") else (res.get("media_url") or ""),
                "media_type": res.get("media_type") or "", "media_name": res.get("media_name") or "",
                "created_at": datetime.now().isoformat(timespec="seconds")}
        self._api_ok({"message": item, "conversation_status": res.get("conversation_status") or "inbox",
                      "request_sent": res.get("conversation_status") == "request"})

    # ------------------------------------------------------------------ 手机端原生管理后台
    def _api_require_admin(self) -> dict | None:
        u = self._api_require_user()
        if not u:
            return None
        if u.get("role") != "admin":
            self._api_err("forbidden", "只有管理员可以进入管理后台", 403)
            return None
        return u

    @staticmethod
    def _admin_user_brief(row: dict) -> dict:
        return {"username": row.get("username") or "", "display_name": row.get("display_name") or row.get("username") or "",
                "avatar": row.get("avatar") or ""}

    def _api_admin_overview(self) -> None:
        if not self._api_require_admin():
            return
        stats = {
            "users": int(db.scalar("SELECT COUNT(*) FROM users")),
            "active_users": int(db.scalar("SELECT COUNT(*) FROM users WHERE status='active'")),
            "posts": int(db.scalar("SELECT COUNT(*) FROM posts")),
            "published": int(db.scalar("SELECT COUNT(*) FROM posts WHERE status='published'")),
            "pending": int(db.scalar("SELECT COUNT(*) FROM posts WHERE status='pending'")),
            "draft": int(db.scalar("SELECT COUNT(*) FROM posts WHERE status='draft'")),
            "rejected": int(db.scalar("SELECT COUNT(*) FROM posts WHERE status='rejected'")),
            "comments": int(db.scalar("SELECT COUNT(*) FROM comments")),
            "comments_pending": int(db.scalar("SELECT COUNT(*) FROM comments WHERE status='pending'")),
            "messages_unread": int(db.scalar("SELECT COUNT(*) FROM messages WHERE read_at IS NULL")),
        }
        pp = db.query(
            """SELECT p.id, p.title, p.status, p.review_note, p.updated_at, p.created_at,
                      u.username, u.display_name, u.avatar
               FROM posts p JOIN users u ON u.id=p.user_id WHERE p.status='pending'
               ORDER BY p.updated_at DESC LIMIT 5""")
        pc = db.query(
            """SELECT cm.id, cm.content, cm.created_at, cm.review_note, p.title AS post_title,
                      u.username, u.display_name, u.avatar
               FROM comments cm JOIN users u ON u.id=cm.user_id JOIN posts p ON p.id=cm.post_id
               WHERE cm.status='pending' ORDER BY cm.created_at DESC LIMIT 5""")
        users = db.query("SELECT id, username, display_name, avatar, role, status, created_at FROM users ORDER BY id DESC LIMIT 5")
        self._api_ok({
            "stats": stats,
            "pending_posts": [{"id": int(p["id"]), "title": p.get("title") or "", "review_note": p.get("review_note") or "",
                               "time": _iso(p.get("updated_at") or p.get("created_at")),
                               "author": self._admin_user_brief(p)} for p in pp],
            "pending_comments": [{"id": int(c["id"]), "content": c.get("content") or "", "post_title": c.get("post_title") or "",
                                  "review_note": c.get("review_note") or "", "time": _iso(c.get("created_at")),
                                  "author": self._admin_user_brief(c)} for c in pc],
            "latest_users": [{"id": int(u["id"]), "username": u.get("username") or "",
                              "display_name": u.get("display_name") or u.get("username") or "",
                              "role": u.get("role") or "user", "status": u.get("status") or "active"} for u in users],
            "moderation_model": db.setting("moderation_model", db.CONFIG.get("ollama_model", "")),
        })

    def _api_admin_posts(self) -> None:
        if not self._api_require_admin():
            return
        status = (self._api_q("status", "pending") or "pending").strip()
        if status not in ("all", "pending", "published", "draft", "rejected"):
            status = "pending"
        where = "1=1" if status == "all" else "p.status=%s"
        params: tuple = () if status == "all" else (status,)
        rows = db.query(
            f"""SELECT p.id, p.title, p.slug, p.status, p.review_note, p.created_at, p.updated_at,
                       p.excerpt, p.content, u.username, u.display_name, u.avatar
                FROM posts p JOIN users u ON u.id=p.user_id WHERE {where}
                ORDER BY FIELD(p.status,'pending','published','draft','rejected'), p.updated_at DESC, p.id DESC LIMIT 60""", params)
        counts = {r["status"]: int(r["c"]) for r in db.query("SELECT status, COUNT(*) AS c FROM posts GROUP BY status")}
        counts["all"] = sum(counts.values())
        items = []
        for p in rows:
            items.append({
                "id": int(p["id"]), "title": p.get("title") or "", "slug": p.get("slug") or "", "status": p.get("status") or "",
                "review_note": p.get("review_note") or "", "created_at": _iso(p.get("created_at")),
                "updated_at": _iso(p.get("updated_at")), "excerpt": p.get("excerpt") or "",
                "content_preview": (p.get("content") or "")[:260], "author": self._admin_user_brief(p),
            })
        self._api_ok({"items": items, "counts": counts, "status": status})

    def _api_admin_post_action(self, pid: int, action: str) -> None:
        admin = self._api_require_admin()
        if not admin:
            return
        post = db.one("SELECT * FROM posts WHERE id=%s", (pid,))
        if not post:
            return self._api_err("not_found", "文章不存在", 404)
        body = self.json_data or {}
        author_url = f"/post/{post['slug']}"
        if action in ("approve", "publish"):
            note = "管理员人工审核通过" if action == "approve" else "管理员直接发布"
            db.execute(
                "UPDATE posts SET status='published', review_status='manual_pass', review_note=%s, published_at=IFNULL(published_at, NOW()), updated_at=NOW() WHERE id=%s",
                (note, pid))
            if int(post["user_id"]) != int(admin["id"]):
                self._notify(int(post["user_id"]), int(admin["id"]), "audit", f"你的文章《{post['title']}》已通过审核并发布 🎉", author_url)
            return self._api_ok({"message": f"已通过并发布《{post['title']}》"})
        if action == "reject":
            reason = str(body.get("reason") or "").strip()[:180] or "管理员未通过审核，请修改后重新提交"
            db.execute(
                "UPDATE posts SET status='rejected', review_status='rejected', review_note=%s, published_at=NULL, updated_at=NOW() WHERE id=%s",
                (reason, pid))
            if int(post["user_id"]) != int(admin["id"]):
                self._notify(int(post["user_id"]), int(admin["id"]), "audit", f"你的文章《{post['title']}》未通过审核：{reason}", f"/edit/{pid}")
            return self._api_ok({"message": f"已驳回《{post['title']}》并通知作者"})
        if action in ("pin", "unpin"):
            val = 1 if action == "pin" else 0
            db.execute("UPDATE posts SET is_pinned=%s WHERE id=%s", (val, pid))
            return self._api_ok({"message": f"已{'置顶' if val else '取消置顶'}《{post['title']}》"})
        if action == "delete":
            self._delete_post(pid)
            return self._api_ok({"message": f"已删除《{post['title']}》"})
        return self._api_err("bad_request", "未知操作", 400)

    def _api_admin_comments(self) -> None:
        if not self._api_require_admin():
            return
        status = (self._api_q("status", "pending") or "pending").strip()
        if status not in ("all", "pending", "approved", "rejected"):
            status = "pending"
        where = "1=1" if status == "all" else "cm.status=%s"
        params: tuple = () if status == "all" else (status,)
        rows = db.query(
            f"""SELECT cm.id, cm.content, cm.status, cm.review_note, cm.created_at, p.title AS post_title, p.slug AS post_slug,
                       u.username, u.display_name, u.avatar
                FROM comments cm JOIN users u ON u.id=cm.user_id JOIN posts p ON p.id=cm.post_id
                WHERE {where} ORDER BY FIELD(cm.status,'pending','approved','rejected'), cm.created_at DESC LIMIT 60""", params)
        counts = {r["status"]: int(r["c"]) for r in db.query("SELECT status, COUNT(*) AS c FROM comments GROUP BY status")}
        counts["all"] = sum(counts.values())
        items = [{
            "id": int(c["id"]), "content": c.get("content") or "", "status": c.get("status") or "",
            "review_note": c.get("review_note") or "", "created_at": _iso(c.get("created_at")),
            "post_title": c.get("post_title") or "", "post_slug": c.get("post_slug") or "",
            "author": self._admin_user_brief(c),
        } for c in rows]
        self._api_ok({"items": items, "counts": counts, "status": status})

    def _api_admin_comment_action(self, cid: int, action: str) -> None:
        admin = self._api_require_admin()
        if not admin:
            return
        c = db.one("SELECT * FROM comments WHERE id=%s", (cid,))
        if not c:
            return self._api_err("not_found", "评论不存在", 404)
        if action == "approve":
            db.execute("UPDATE comments SET status='approved' WHERE id=%s", (cid,))
            if int(c["user_id"]) != int(admin["id"]):
                slug = self._slug_for_post(int(c["post_id"]))
                self._notify(int(c["user_id"]), int(admin["id"]), "audit", "你的评论已通过人工审核并公开显示", f"/post/{slug}#comment-{cid}")
            return self._api_ok({"message": "评论已通过并公开"})
        if action == "reject":
            db.execute("UPDATE comments SET status='rejected', review_note=%s WHERE id=%s", ("管理员人工复核未通过", cid))
            if int(c["user_id"]) != int(admin["id"]):
                self._notify(int(c["user_id"]), int(admin["id"]), "audit", "你的评论未通过人工复核，未公开显示", "/notifications")
            return self._api_ok({"message": "评论已驳回"})
        if action == "delete":
            db.execute("DELETE FROM comments WHERE id=%s", (cid,))
            return self._api_ok({"message": "评论已删除"})
        return self._api_err("bad_request", "未知操作", 400)

    def _api_admin_users(self) -> None:
        if not self._api_require_admin():
            return
        q = (self._api_q("q", "") or "").strip()[:60]
        where, params = "1=1", []
        if q:
            pat = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where = "(u.username LIKE %s OR u.display_name LIKE %s OR u.email LIKE %s)"
            params = [pat, pat, pat]
        rows = db.query(
            f"""SELECT u.id, u.username, u.display_name, u.avatar, u.email, u.role, u.status, u.created_at, u.last_login_at,
                       (SELECT COUNT(*) FROM posts p WHERE p.user_id=u.id) AS posts_count,
                       (SELECT COUNT(*) FROM follows f WHERE f.following_id=u.id) AS followers_count
                FROM users u WHERE {where} ORDER BY (u.role='admin') DESC, u.id ASC LIMIT 80""", tuple(params))
        items = [{
            "id": int(u["id"]), "username": u.get("username") or "", "display_name": u.get("display_name") or u.get("username") or "",
            "email": u.get("email") or "", "role": u.get("role") or "user", "status": u.get("status") or "active",
            "created_at": _iso(u.get("created_at")), "posts_count": int(u.get("posts_count") or 0),
            "followers_count": int(u.get("followers_count") or 0), "is_self": int(u["id"]) == int(self.user["id"]),
        } for u in rows]
        self._api_ok({"items": items, "total": len(items)})

    def _api_admin_user_action(self, uid: int, action: str) -> None:
        admin = self._api_require_admin()
        if not admin:
            return
        u = db.one("SELECT * FROM users WHERE id=%s", (uid,))
        if not u:
            return self._api_err("not_found", "成员不存在", 404)
        if uid == int(admin["id"]):
            return self._api_err("bad_request", "不能修改自己的角色或封禁自己", 400)
        body = self.json_data or {}
        if action == "role":
            new_role = str(body.get("role") or "").strip()
            if new_role not in ("admin", "user"):
                new_role = "user" if u.get("role") == "admin" else "admin"
            db.execute("UPDATE users SET role=%s WHERE id=%s", (new_role, uid))
            self._notify(uid, int(admin["id"]), "admin", f"你的账号角色已被管理员调整为「{'管理员' if new_role == 'admin' else '普通成员'}」", "/")
            return self._api_ok({"message": f"已将 @{u['username']} 设为{'管理员' if new_role == 'admin' else '普通成员'}"})
        if action == "status":
            new_status = str(body.get("status") or "").strip()
            if new_status not in ("active", "banned"):
                new_status = "banned" if u.get("status") == "active" else "active"
            db.execute("UPDATE users SET status=%s WHERE id=%s", (new_status, uid))
            if new_status == "banned":
                db.execute("DELETE FROM sessions WHERE user_id=%s", (uid,))
            else:
                self._notify(uid, int(admin["id"]), "admin", "你的账号已解除封禁，欢迎回来。", "/")
            return self._api_ok({"message": f"已{'封禁' if new_status == 'banned' else '解封'} @{u['username']}"})
        return self._api_err("bad_request", "未知操作", 400)

    def _api_admin_settings_get(self) -> None:
        if not self._api_require_admin():
            return
        s = db.settings()
        keys = ("site_name", "site_tagline", "site_description", "site_keywords", "footer_text", "posts_per_page",
                "allow_register", "allow_comment", "comment_need_review", "human_verify_enabled",
                "moderation_model", "moderation_timeout", "moderation_prompt", "moderation_comment_prompt")
        out = {k: s.get(k, db.setting(k, "")) for k in keys}
        out["moderation_model"] = db.setting("moderation_model", db.CONFIG.get("ollama_model", ""))
        out["defaults"] = {
            "site_name": "琮盉", "posts_per_page": "9", "allow_register": "1", "allow_comment": "1",
            "comment_need_review": "0", "human_verify_enabled": "1", "moderation_timeout": "240",
        }
        self._api_ok({"settings": out})

    def _api_admin_settings_post(self) -> None:
        if not self._api_require_admin():
            return
        body = self.json_data or {}
        def gv(k, default=""):
            v = body.get(k, default)
            return str(v if v is not None else "")
        site_name = gv("site_name").strip()[:30]
        if not site_name:
            return self._api_err("bad_request", "站点名称不能为空", 400)
        try:
            per = max(3, min(30, int(gv("posts_per_page", "9") or 9)))
        except ValueError:
            per = 9
        cur = db.settings()
        updates = {"site_name": site_name, "posts_per_page": str(per)}
        for k, limit in (("site_tagline", 120), ("site_description", 300), ("site_keywords", 200), ("footer_text", 120)):
            if k in body:
                updates[k] = gv(k).strip()[:limit]
        for k in ("allow_register", "allow_comment", "comment_need_review", "human_verify_enabled"):
            if k in body:
                updates[k] = "1" if gv(k) == "1" else "0"
        for k, v in updates.items():
            db.save_setting(k, v)
        if "moderation_model" in body:
            model_val = gv("moderation_model").strip()
            if re.fullmatch(r"[A-Za-z0-9_.:/\-]{1,120}", model_val or ""):
                db.save_setting("moderation_model", model_val)
        for key in ("moderation_prompt", "moderation_comment_prompt"):
            if key in body:
                db.save_setting(key, gv(key).strip()[:4000])
        try:
            mt = max(30, min(600, int(gv("moderation_timeout", "240") or 240)))
        except Exception:
            mt = 240
        db.save_setting("moderation_timeout", str(mt))
        self._api_ok({"message": "站点设置已保存，全站立即生效"})

    def _api_admin_ai_retry(self, pid: int) -> None:
        u = self._api_require_user()
        if not u:
            return
        if u.get("role") != "admin":
            return self._api_err("forbidden", "只有管理员可以操作 AI 复审", 403)
        ok, msg, post = moderation_flow.retry_post_with_ai(pid, manual=True)
        if not post:
            return self._api_err("not_found", msg, 404)
        p = db.one("SELECT * FROM posts WHERE id=%s", (int(pid),)) or {}
        self._api_ok({
            "ok": True, "retried": True, "ai_ok": bool(ok), "message": msg,
            "status": p.get("status"), "review_note": p.get("review_note") or "",
            "ai_retry_count": int(p.get("ai_retry_count") or 0),
            "ai_retry_after": _iso(p.get("ai_retry_after")),
            "post": _post_dict(p, self._api_base(), self.user),
        })

    def _api_unread(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        self._api_ok(social_extra.unread_snapshot(int(u["id"])))

    def _api_stream(self) -> None:
        """SSE 实时推送未读数与最新通知/私信摘要；EventSource 同源携带登录 Cookie。"""
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def emit(event: str, data: dict) -> None:
            payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")
            self.wfile.write(payload)
            self.wfile.flush()

        def sig(snap: dict) -> tuple:
            return (snap.get("notifications"), snap.get("messages"), snap.get("requests"),
                    snap.get("last_notification_id"), snap.get("last_message_id"))

        try:
            snap = social_extra.unread_snapshot(uid)
            emit("unread", snap)
            last_sig = sig(snap)
            for i in range(150):
                time.sleep(2)
                snap = social_extra.unread_snapshot(uid)
                cur = sig(snap)
                if cur != last_sig:
                    last_sig = cur
                    emit("unread", snap)
                if i % 8 == 7:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
            emit("reconnect", {"reason": "stream_timeout"})
        except Exception:
            return

    def _api_mutes(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        base = self._api_base()
        blocked = db.query("SELECT u.id,u.username,u.display_name,u.avatar,u.bio,u.role,u.is_ai FROM blocks b JOIN users u ON u.id=b.blocked_id WHERE b.blocker_id=%s ORDER BY b.created_at DESC", (uid,))
        muted = db.query("SELECT u.id,u.username,u.display_name,u.avatar,u.bio,u.role,u.is_ai FROM mutes m JOIN users u ON u.id=m.muted_id WHERE m.muter_id=%s ORDER BY m.created_at DESC", (uid,))
        self._api_ok({
            "blocked": [_user_dict(x) for x in blocked],
            "muted": [_user_dict(x) for x in muted],
            "muted_words": social_extra.muted_words(uid),
        })

    def _api_muted_word(self, add: bool = True) -> None:
        u = self._api_require_user()
        if not u:
            return
        word = (self._get("word") or "").strip()
        try:
            if add:
                word = social_extra.add_muted_word(int(u["id"]), word)
            else:
                social_extra.remove_muted_word(int(u["id"]), word)
        except ValueError as exc:
            return self._api_err("bad_request", str(exc), 400)
        self._api_ok({"word": word, "muted_words": social_extra.muted_words(int(u["id"]))})

    def _api_user_relation(self, username: str, kind: str) -> None:
        u = self._api_require_user()
        if not u:
            return
        other = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not other:
            return self._api_err("not_found", "用户不存在", 404)
        try:
            if kind == "block":
                state = social_extra.toggle_block(int(u["id"]), int(other["id"]))
                data = {"ok": True, "username": username, "blocked": state, "muted": False}
            else:
                state = social_extra.toggle_mute(int(u["id"]), int(other["id"]))
                data = {"ok": True, "username": username, "muted": state, "blocked": False}
        except ValueError as exc:
            return self._api_err("bad_request", str(exc), 400)
        data["is_blocked"] = social_extra.has_blocked(int(u["id"]), int(other["id"]))
        data["is_muted"] = social_extra.is_muted(int(u["id"]), int(other["id"]))
        self._api_ok(data)

    def _api_poll_vote(self, slug: str) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        row = db.one("SELECT * FROM posts WHERE slug=%s", (slug,))
        if not row or row.get("status") != "published":
            return self._api_err("not_found", "帖子不存在", 404)
        if social_extra.is_blocked_between(uid, int(row.get("user_id") or 0)):
            return self._api_err("blocked", "你们之间存在拉黑关系，无法投票", 403)
        raw = (self._get("option_idx") or "").strip()
        if not raw.isdigit():
            return self._api_err("bad_request", "请选择一个选项", 400)
        try:
            data = social_extra.vote_poll(row, uid, int(raw))
        except ValueError as exc:
            return self._api_err("bad_request", str(exc), 400)
        self._api_ok({"ok": True, "poll": data, "slug": slug})

    def _api_message_request(self, username: str, action: str) -> None:
        u = self._api_require_user()
        if not u:
            return
        other = db.one("SELECT id, username FROM users WHERE username=%s", (username,))
        if not other:
            return self._api_err("not_found", "用户不存在", 404)
        conv = social_extra.find_conversation(int(u["id"]), int(other["id"]))
        if not conv:
            return self._api_err("not_found", "没有找到这个会话", 404)
        if action == "accept":
            ok = social_extra.accept_conversation(int(conv["id"]), int(u["id"]))
            if not ok:
                return self._api_err("forbidden", "无权操作这个会话", 403)
            return self._api_ok({"ok": True, "accepted": True, "conv_status": "inbox"})
        ok = social_extra.decline_conversation(int(conv["id"]), int(u["id"]))
        if not ok:
            return self._api_err("forbidden", "无权操作这个会话", 403)
        self._api_ok({"ok": True, "declined": True, "conv_status": "declined"})

    def _api_edit_post(self, slug: str) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        old = db.one("SELECT * FROM posts WHERE slug=%s", (slug,))
        if not old:
            return self._api_err("not_found", "帖子不存在", 404)
        if old.get("kind") == "article":
            return self._api_err("bad_request", "长文请在网页端编辑", 400)
        can_manage = u.get("role") == "admin" or uid == int(old.get("user_id") or 0)
        if not can_manage:
            ai = db.one("SELECT owner_id FROM ai_authors WHERE user_id=%s", (old.get("user_id"),))
            can_manage = bool(ai and int(ai.get("owner_id") or 0) == uid)
        if not can_manage:
            return self._api_err("forbidden", "没有权限编辑这条帖子", 403)
        content = (self._get("content") or "").strip()
        if len(content) < 2:
            return self._api_err("too_short", "至少写 2 个字", 400)
        if len(content) > 1000:
            return self._api_err("too_long", "短帖最多 1000 个字", 400)
        reply_policy = social_extra.normalize_reply_policy(self._get("reply_policy", old.get("reply_policy") or "everyone"))
        sensitive = 1 if str(self._get("sensitive", "1" if int(old.get("is_sensitive") or 0) else "0")).strip().lower() in ("1", "true", "on", "yes") else 0
        action = (self._get("action") or "submit").strip().lower()
        old_status = old.get("status") or "published"
        is_admin = u.get("role") == "admin"
        status, review_status, review_note = old_status, old.get("review_status") or "manual_pass", old.get("review_note") or ""
        if action == "draft":
            status, review_status, review_note = "draft", "none", ""
        elif old_status == "draft":
            mod = moderation.moderate_post(content[:30], content)
            review_status, review_note = mod["review_status"], mod["review_note"]
            if mod["decision"] == "flag":
                status = "pending"
            else:
                status = "published"
                if mod["is_sensitive"]:
                    sensitive = 1
        elif not is_admin:
            mod = moderation.moderate_post(content[:30], content)
            review_status, review_note = mod["review_status"], mod["review_note"]
            if mod["decision"] == "flag":
                status = "pending"
            else:
                status = old_status if old_status in ("published", "scheduled") else "published"
                if mod["is_sensitive"]:
                    sensitive = 1
        else:
            status = old_status if old_status in ("published", "scheduled", "draft", "pending") else "published"
            review_status, review_note = "manual_pass", "管理员直接编辑发布"
        new_cover = None
        new_media = None
        try:
            cf = [x for x in self._file("cover") if x.get("filename") and x.get("data")]
            if cf:
                new_cover = media.save_cover(cf[0]["data"], cf[0]["filename"])
            mf = [x for x in self._file("media") if x.get("filename") and x.get("data")]
            if mf:
                new_media = media.save_post_media(mf[0]["data"], mf[0]["filename"])
        except ValueError as exc:
            if new_cover:
                media.remove_upload(new_cover["url"], "covers")
            return self._api_err("bad_media", str(exc), 400)
        title_src = re.sub(r"#([^#\s<>]{1,20})#?", "", content)
        title = re.sub(r"\s+", " ", title_src).strip()[:30] or (old.get("title") or "一条动态")
        excerpt = re.sub(r"\s+", " ", content)[:160]
        cover_url = new_cover["url"] if new_cover else (old.get("cover") or "")
        media_url = new_media["url"] if new_media else (old.get("media_url") or "")
        media_type = new_media["type"] if new_media else (old.get("media_type") or "")
        published_at = old.get("published_at")
        if status == "published" and not published_at:
            published_at = datetime.now()
        db.execute(
            """UPDATE posts SET title=%s, excerpt=%s, content=%s, cover=%s, media_url=%s, media_type=%s,
                               reply_policy=%s, is_sensitive=%s, status=%s, review_status=%s, review_note=%s,
                               edited_at=NOW(), edit_count=edit_count+1, updated_at=NOW(), published_at=%s WHERE id=%s""",
            (title[:120], excerpt, content, cover_url, media_url, media_type, reply_policy, sensitive,
             status, review_status, str(review_note or "")[:480], published_at, int(old["id"])),
        )
        if new_cover and old.get("cover") and old.get("cover") != cover_url:
            media.remove_upload(old["cover"], "covers")
        if new_media and old.get("media_url") and old.get("media_url") != media_url:
            media.remove_upload(old["media_url"], "media")
        if new_cover or new_media:
            try:
                import moderation_vision
                moderation_vision.reset_and_enqueue(int(old["id"]))
            except Exception:
                pass
        elif cover_url or media_url:
            try:
                import moderation_vision
                moderation_vision.enqueue_post(int(old["id"]))
            except Exception:
                pass
        try:
            import ai_writer
            self._save_tags_x(int(old["id"]), ai_writer.extract_hashtags(content))
        except Exception:
            pass
        if status == "pending" and not is_admin:
            self._notify_admins(uid, "audit", f"有一条编辑后的帖子等待人工复核：《{title}》", "/admin/posts?status=pending")
            try: moderation_flow.schedule_retry_if_needed(int(old["id"]))
            except Exception: pass
        row = db.one(self._api_select() + "WHERE p.id=%s", (uid, uid, uid, int(old["id"])))
        self._api_ok({"post": _post_dict(row, self._api_base(), self.user, reveal=True), "status": status,
                      "review_note": review_note, "is_edited": True})

    def _api_ai_generate(self) -> None:
        path_base_video = self.path_dec.rstrip("/").endswith("/ai/video")
        u = self._api_require_user()
        if not u:
            return
        aid_raw = (self._get("id") or "").strip()
        if not aid_raw.isdigit():
            return self._api_err("bad_request", "缺少 AI 作家 id", 400)
        aid = int(aid_raw)
        author = db.one("SELECT a.*, u.username, u.display_name, u.avatar, u.bio FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.id=%s", (aid,))
        if not author:
            return self._api_err("not_found", "AI 作家不存在", 404)
        allowed = u.get("role") == "admin" or int(author.get("owner_id") or 0) == int(u["id"])
        if not allowed:
            return self._api_err("forbidden", "只能让自己创建的 AI 作家生成内容", 403)
        try:
            import ai_writer
            mode = (self._get("mode") or ("video" if path_base_video else "")).strip().lower()
            topic = (self._get("topic") or "").strip()[:80]
            result = ai_writer.generate_for_author(aid, topic, mode="video" if mode == "video" else "")
        except Exception as exc:  # noqa: BLE001
            return self._api_err("generate_failed", f"生成失败：{exc}", 500)
        self._api_ok({"result": result if isinstance(result, dict) else {"detail": str(result)}})

    # ------------------------------------------------------------------ profile / avatar / password
    def _api_update_profile(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        display = (self._get("display_name") or "").strip()
        email = (self._get("email") or "").strip().lower()
        bio = (self._get("bio") or "").strip()[:300]
        if not display or len(display) > 30:
            return self._api_err("bad_display_name", "显示名不能为空且不超过 30 个字", 400)
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 120:
            return self._api_err("bad_email", "请输入有效的邮箱地址", 400)
        other = db.one("SELECT id FROM users WHERE email=%s AND id<>%s", (email, uid))
        if other:
            return self._api_err("email_taken", "这个邮箱已被其他账号使用", 409)
        db.execute("UPDATE users SET display_name=%s, email=%s, bio=%s WHERE id=%s", (display, email, bio, uid))
        self._refresh_user()
        self._api_ok({"user": _user_dict(self.user, private=True), "message": "基本资料已保存"})

    def _api_change_password(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        current = self._get("current_password") or ""
        new = self._get("new_password") or ""
        confirm = self._get("confirm_password") or new
        row = db.one("SELECT password_hash FROM users WHERE id=%s", (uid,))
        if not row or not authlib.verify_password(current, row["password_hash"]):
            return self._api_err("wrong_password", "当前密码不正确", 400)
        problem = authlib.password_problem(new)
        if problem:
            return self._api_err("weak_password", problem, 400)
        if new != confirm:
            return self._api_err("password_mismatch", "两次输入的新密码不一致", 400)
        db.execute("UPDATE users SET password_hash=%s WHERE id=%s", (authlib.hash_password(new), uid))
        # 其他设备的旧会话全部失效，保留当前这台
        db.execute("DELETE FROM sessions WHERE user_id=%s AND token<>%s", (uid, self.session_token or ""))
        self._api_ok({"message": "密码已更新，其他设备需要重新登录"})

    def _api_update_avatar(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        uid = int(u["id"])
        raw = self._get("data") or ""
        filename = (self._get("filename") or "avatar.jpg").strip()[:120] or "avatar.jpg"
        if not raw:
            return self._api_err("bad_request", "缺少图片数据", 400)
        if raw.startswith("data:") and "," in raw:
            raw = raw.split(",", 1)[1]
        try:
            data = base64.b64decode(raw, validate=False)
        except (binascii.Error, ValueError):
            return self._api_err("bad_image", "图片数据不是有效的 Base64", 400)
        if not data:
            return self._api_err("bad_image", "图片内容为空", 400)
        if len(data) > 8 * 1024 * 1024:
            return self._api_err("too_large", "头像文件超过 8MB，请换一张小一点的", 413)
        import media
        try:
            saved = media.save_avatar(data, filename, uid)
        except ValueError as exc:
            return self._api_err("bad_image", str(exc), 400)
        except Exception as exc:  # noqa: BLE001
            return self._api_err("avatar_failed", f"头像处理失败：{exc}", 500)
        old = u.get("avatar") or ""
        db.execute("UPDATE users SET avatar=%s WHERE id=%s", (saved["url"], uid))
        if old.startswith("/uploads/avatars/"):
            try:
                media.remove_upload(old, "avatars")
            except Exception:
                pass
        self._refresh_user()
        self._api_ok({
            "user": _user_dict(self.user, private=True),
            "avatar": saved["url"],
            "message": f"头像已压缩（{saved['raw_bytes'] // 1024}KB → {saved['bytes'] // 1024}KB，256×256 JPEG）并更新",
        })

    # ------------------------------------------------------------------ AI 作家对话
    def _api_ai_chat(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        message = (self._get("message") or "").strip()
        if not message:
            return self._api_err("bad_request", "先说点什么吧", 400)
        if len(message) > 500:
            return self._api_err("too_long", "一次最多说 500 个字", 400)
        aid_raw = (self._get("author_id") or "").strip()
        author = None
        if aid_raw.isdigit():
            author = db.one("SELECT id, name FROM ai_authors WHERE id=%s", (int(aid_raw),))
        if not author:
            author = db.one("SELECT id, name FROM ai_authors WHERE enabled=1 ORDER BY is_builtin DESC, id ASC LIMIT 1")
        if not author:
            author = db.one("SELECT id, name FROM ai_authors ORDER BY is_builtin DESC, id ASC LIMIT 1")
        if not author:
            return self._api_err("no_author", "还没有可用的 AI 作家，先在后台创建一位吧", 404)
        history = self.json_data.get("history") if isinstance(self.json_data, dict) else None
        if not isinstance(history, list):
            history = []
        try:
            import ai_writer
            res = ai_writer.chat_with_author(int(author["id"]), message, history)
        except Exception as exc:  # noqa: BLE001
            return self._api_err("chat_failed", f"AI 作家开小差了：{exc}", 502)
        res["ok"] = True
        res["author_id"] = int(author["id"])
        res["can_manage"] = bool(u.get("role") == "admin" or int(author.get("owner_id") or 0) == int(u["id"]))
        # 重新查 owner 判断权限
        row = db.one("SELECT owner_id, auto_publish FROM ai_authors WHERE id=%s", (int(author["id"]),))
        if row:
            res["can_manage"] = bool(u.get("role") == "admin" or int(row.get("owner_id") or 0) == int(u["id"]))
            res["auto_publish"] = bool(int(row.get("auto_publish") or 0))
        self._api_ok(res)

    def _api_ai_chat_publish(self) -> None:
        u = self._api_require_user()
        if not u:
            return
        aid_raw = (self._get("author_id") or "").strip()
        title = (self._get("title") or "").strip()[:80]
        content = (self._get("content") or "").strip()
        if not aid_raw.isdigit():
            return self._api_err("bad_request", "缺少 AI 作家 id", 400)
        author = db.one("SELECT * FROM ai_authors WHERE id=%s", (int(aid_raw),))
        if not author:
            return self._api_err("not_found", "AI 作家不存在", 404)
        allowed = u.get("role") == "admin" or int(author.get("owner_id") or 0) == int(u["id"])
        if not allowed:
            return self._api_err("forbidden", "只有管理员或这位作家的创建者才能代 TA 发布", 403)
        try:
            import ai_writer
            res = ai_writer.publish_ai_post(int(author["id"]), title, content)
        except ValueError as exc:
            return self._api_err("bad_draft", str(exc), 400)
        except Exception as exc:  # noqa: BLE001
            return self._api_err("publish_failed", f"发布失败：{exc}", 500)
        row = db.one(self._api_select() + "WHERE p.id=%s", (int(u["id"]), int(u["id"]), int(u["id"]), int(res["post_id"])))
        res["post"] = _post_dict(row, self._api_base(), self.user, reveal=True) if row else None
        res["ok"] = True
        self._api_ok(res)
