#!/usr/bin/env python3
"""琮盉 v1.5 扩展能力：拉黑/静音/屏蔽词、投票、媒体、私信媒体与消息请求、定时发布、回复权限。"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta

import db
import media

POLL_MAX_OPTIONS = 4
POLL_MIN_OPTIONS = 2
POLL_OPTION_MAX_LEN = 80
REPLY_POLICIES = {
    "everyone": "所有人",
    "following": "你关注的人",
    "mentioned": "仅提及的人",
    "none": "关闭回复",
}


# ============================================================ blocks / mutes / muted words
def _ids(rows: list[dict], key: str) -> set[int]:
    return {int(r[key]) for r in rows if r.get(key) is not None}


def blocked_ids(uid: int) -> set[int]:
    if not uid:
        return set()
    return _ids(db.query("SELECT blocked_id FROM blocks WHERE blocker_id=%s", (int(uid),)), "blocked_id")


def blocked_me_ids(uid: int) -> set[int]:
    if not uid:
        return set()
    return _ids(db.query("SELECT blocker_id FROM blocks WHERE blocked_id=%s", (int(uid),)), "blocker_id")


def muted_ids(uid: int) -> set[int]:
    if not uid:
        return set()
    return _ids(db.query("SELECT muted_id FROM mutes WHERE muter_id=%s", (int(uid),)), "muted_id")


def hidden_author_ids(uid: int) -> set[int]:
    return blocked_ids(uid) | blocked_me_ids(uid) | muted_ids(uid)


def is_blocked_between(a: int, b: int) -> bool:
    if not a or not b or int(a) == int(b):
        return False
    row = db.one(
        "SELECT 1 AS x FROM blocks WHERE (blocker_id=%s AND blocked_id=%s) OR (blocker_id=%s AND blocked_id=%s) LIMIT 1",
        (int(a), int(b), int(b), int(a)),
    )
    return bool(row)


def has_blocked(uid: int, target_id: int) -> bool:
    if not uid or not target_id:
        return False
    return bool(db.one("SELECT 1 AS x FROM blocks WHERE blocker_id=%s AND blocked_id=%s", (int(uid), int(target_id))))


def is_muted(uid: int, target_id: int) -> bool:
    if not uid or not target_id:
        return False
    return bool(db.one("SELECT 1 AS x FROM mutes WHERE muter_id=%s AND muted_id=%s", (int(uid), int(target_id))))


def toggle_block(blocker_id: int, blocked_id: int) -> bool:
    if int(blocker_id) == int(blocked_id):
        raise ValueError("不能拉黑自己")
    ex = has_blocked(blocker_id, blocked_id)
    if ex:
        db.execute("DELETE FROM blocks WHERE blocker_id=%s AND blocked_id=%s", (int(blocker_id), int(blocked_id)))
        return False
    db.execute("INSERT IGNORE INTO blocks (blocker_id, blocked_id) VALUES (%s,%s)", (int(blocker_id), int(blocked_id)))
    # 拉黑同时解除双向关注，并移除自己的静音记录
    db.execute("DELETE FROM follows WHERE (follower_id=%s AND following_id=%s) OR (follower_id=%s AND following_id=%s)",
               (int(blocker_id), int(blocked_id), int(blocked_id), int(blocker_id)))
    db.execute("DELETE FROM mutes WHERE muter_id=%s AND muted_id=%s", (int(blocker_id), int(blocked_id)))
    return True


def toggle_mute(muter_id: int, muted_id: int) -> bool:
    if int(muter_id) == int(muted_id):
        raise ValueError("不能静音自己")
    if has_blocked(muter_id, muted_id):
        raise ValueError("你已拉黑对方，无需再静音")
    ex = is_muted(muter_id, muted_id)
    if ex:
        db.execute("DELETE FROM mutes WHERE muter_id=%s AND muted_id=%s", (int(muter_id), int(muted_id)))
        return False
    db.execute("INSERT IGNORE INTO mutes (muter_id, muted_id) VALUES (%s,%s)", (int(muter_id), int(muted_id)))
    return True


def muted_words(uid: int) -> list[str]:
    if not uid:
        return []
    return [str(r["word"]) for r in db.query("SELECT word FROM muted_words WHERE user_id=%s ORDER BY created_at DESC", (int(uid),))]


def add_muted_word(uid: int, word: str) -> str:
    word = re.sub(r"\s+", " ", str(word or "")).strip()[:40]
    if len(word) < 1:
        raise ValueError("屏蔽词不能为空")
    if len(muted_words(uid)) >= 100:
        raise ValueError("屏蔽词最多 100 个")
    db.execute("INSERT IGNORE INTO muted_words (user_id, word) VALUES (%s,%s)", (int(uid), word))
    return word


def remove_muted_word(uid: int, word: str) -> None:
    db.execute("DELETE FROM muted_words WHERE user_id=%s AND word=%s", (int(uid), str(word or "").strip()))


def text_hits_words(text: str, words: list[str]) -> bool:
    if not text or not words:
        return False
    low = text.lower()
    return any(w.lower() in low for w in words if w)


def filter_posts(posts: list[dict], uid: int) -> list[dict]:
    """过滤被拉黑/静音作者以及命中屏蔽词的帖子（仅对登录用户生效）。"""
    if not uid or not posts:
        return posts
    hidden = hidden_author_ids(uid)
    words = muted_words(uid)
    if not hidden and not words:
        return posts
    out = []
    for p in posts:
        author_id = int(p.get("user_id") or (p.get("author") or {}).get("id") or 0)
        if author_id and author_id in hidden:
            continue
        if words:
            blob = " ".join(str(p.get(k) or "") for k in ("title", "excerpt", "content"))
            if text_hits_words(blob, words):
                continue
        out.append(p)
    return out


def filter_comments(comments: list[dict], uid: int) -> list[dict]:
    if not uid or not comments:
        return comments
    hidden = blocked_ids(uid) | blocked_me_ids(uid)
    words = muted_words(uid)
    if not hidden and not words:
        return comments
    return [c for c in comments if int(c.get("user_id") or 0) not in hidden and not text_hits_words(c.get("content") or "", words)]


# ============================================================ polls
def normalize_poll_options(raw: list[str]) -> list[str]:
    opts = []
    for v in raw or []:
        t = re.sub(r"\s+", " ", str(v or "")).strip()
        if t:
            opts.append(t[:POLL_OPTION_MAX_LEN])
    return opts[:POLL_MAX_OPTIONS]


def build_poll(options: list[str], days: int = 3) -> tuple[str | None, datetime | None]:
    opts = normalize_poll_options(options)
    if not opts:
        return None, None
    opts = [o for o in opts if o]
    if len(opts) < POLL_MIN_OPTIONS:
        raise ValueError(f"投票至少需要 {POLL_MIN_OPTIONS} 个非空选项")
    days = max(1, min(int(days or 3), 30))
    return json.dumps({"options": opts}, ensure_ascii=False), datetime.now() + timedelta(days=days)


def poll_options(post: dict) -> list[str]:
    raw = post.get("poll_json")
    if not raw:
        return []
    if isinstance(raw, dict):
        return list(raw.get("options") or [])
    try:
        data = json.loads(raw)
        return [str(x) for x in (data.get("options") or [])]
    except Exception:
        return []


def poll_data(post: dict, uid: int = 0) -> dict | None:
    cache = post.get("_poll_cache")
    if isinstance(cache, dict):
        return cache
    opts = poll_options(post)
    if not opts:
        return None
    pid = int(post.get("id") or 0)
    rows = db.query("SELECT option_idx, COUNT(*) AS n FROM poll_votes WHERE post_id=%s GROUP BY option_idx", (pid,)) if pid else []
    counts = {int(r["option_idx"]): int(r["n"]) for r in rows}
    total = sum(counts.values())
    mine = None
    if uid and pid:
        row = db.one("SELECT option_idx FROM poll_votes WHERE post_id=%s AND user_id=%s", (pid, int(uid)))
        if row:
            mine = int(row["option_idx"])
    ends = post.get("poll_ends_at")
    ended = bool(ends and str(ends) < str(datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    if isinstance(ends, datetime):
        ended = ended or ends <= datetime.now()
    results = []
    for idx, text in enumerate(opts):
        n = counts.get(idx, 0)
        pct = round(n * 100 / total, 1) if total else 0.0
        results.append({"text": text, "votes": n, "percent": pct})
    data = {"options": results, "total_votes": total, "mine": mine, "ended": ended,
            "ends_at": str(ends) if ends else ""}
    post["_poll_cache"] = data
    return data


def vote_poll(post: dict, uid: int, idx: int) -> dict:
    if not uid:
        raise ValueError("请先登录后再投票")
    opts = poll_options(post)
    if not opts:
        raise ValueError("这条帖子没有投票")
    if idx < 0 or idx >= len(opts):
        raise ValueError("选项不存在")
    data = poll_data(dict(post), uid)
    if data and data.get("ended"):
        raise ValueError("投票已结束")
    db.execute(
        "INSERT INTO poll_votes (post_id, user_id, option_idx) VALUES (%s,%s,%s) "
        "ON DUPLICATE KEY UPDATE option_idx=VALUES(option_idx), created_at=NOW()",
        (int(post["id"]), int(uid), int(idx)),
    )
    post.pop("_poll_cache", None)
    return poll_data(post, uid) or {}


# ============================================================ reply policy
def normalize_reply_policy(value: str) -> str:
    v = str(value or "everyone").strip().lower()
    return v if v in REPLY_POLICIES else "everyone"


def can_reply(post: dict, user: dict | None) -> bool:
    if not user:
        return False
    policy = normalize_reply_policy(post.get("reply_policy") or "everyone")
    uid = int(user.get("id") or 0)
    author_id = int(post.get("user_id") or 0)
    if user.get("role") == "admin" or uid == author_id:
        return True
    if not int(post.get("allow_comments") if post.get("allow_comments") is not None else 1):
        return False
    if policy == "everyone":
        return True
    if policy == "none":
        return False
    uname = str(user.get("username") or "")
    mentioned = set(re.findall(r"@([A-Za-z0-9_]{2,24})", str(post.get("content") or "")))
    if policy == "mentioned":
        return uname in mentioned
    if policy == "following":
        if uname in mentioned:
            return True
        return bool(db.one("SELECT 1 AS x FROM follows WHERE follower_id=%s AND following_id=%s", (author_id, uid)))
    return False


# ============================================================ conversations / DMs
def ordered_pair(a: int, b: int) -> tuple[int, int]:
    return (int(a), int(b)) if int(a) < int(b) else (int(b), int(a))


def find_conversation(a: int, b: int) -> dict | None:
    lo, hi = ordered_pair(a, b)
    return db.one("SELECT * FROM conversations WHERE user_a=%s AND user_b=%s", (lo, hi))


def conversation_peer(conv: dict, uid: int) -> int:
    return int(conv["user_b"]) if int(conv["user_a"]) == int(uid) else int(conv["user_a"])


def ensure_conversation(sender_id: int, recipient_id: int) -> tuple[dict, bool]:
    """返回 (会话, 是否新建)。如果对方未关注发送者且是新会话，则进入消息请求箱。"""
    sender_id, recipient_id = int(sender_id), int(recipient_id)
    conv = find_conversation(sender_id, recipient_id)
    if conv:
        return conv, False
    lo, hi = ordered_pair(sender_id, recipient_id)
    recipient_follows = bool(db.one("SELECT 1 AS x FROM follows WHERE follower_id=%s AND following_id=%s", (recipient_id, sender_id)))
    status = "inbox" if recipient_follows else "request"
    cid = int(db.execute(
        "INSERT INTO conversations (user_a, user_b, conv_status, request_by, accepted_at, last_message_at) VALUES (%s,%s,%s,%s,%s,NOW())",
        (lo, hi, status, sender_id, datetime.now() if status == "inbox" else None),
    ))
    return db.one("SELECT * FROM conversations WHERE id=%s", (cid,)) or {}, True


def send_message(sender: dict, recipient: dict, content: str, media_info: dict | None = None) -> dict:
    uid, oid = int(sender["id"]), int(recipient["id"])
    if uid == oid:
        raise ValueError("不能给自己发私信")
    if is_blocked_between(uid, oid):
        raise ValueError("你们之间存在拉黑关系，无法发送私信")
    content = str(content or "").strip()
    if len(content) > 1000:
        raise ValueError("单条消息不能超过 1000 字")
    if not content and not media_info:
        raise ValueError("消息不能为空")
    conv, _new = ensure_conversation(uid, oid)
    if conv.get("conv_status") == "declined":
        raise ValueError("对方已拒绝你的消息请求")
    if conv.get("conv_status") == "request" and int(conv.get("request_by") or 0) != uid:
        # 收件人直接回复消息请求，视为接受
        db.execute("UPDATE conversations SET conv_status='inbox', accepted_at=NOW() WHERE id=%s", (int(conv["id"]),))
        conv["conv_status"] = "inbox"
    mid = int(db.execute(
        "INSERT INTO messages (conversation_id, sender_id, recipient_id, content, media_url, media_type, media_name) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (int(conv["id"]), uid, oid, content,
         (media_info or {}).get("url", ""), (media_info or {}).get("type", ""), (media_info or {}).get("name", "")),
    ))
    db.execute("UPDATE conversations SET last_message_at=NOW() WHERE id=%s", (int(conv["id"]),))
    return {"id": mid, "conversation_id": int(conv["id"]), "conversation_status": conv.get("conv_status") or "inbox",
            "content": content, "media_url": (media_info or {}).get("url", ""), "media_type": (media_info or {}).get("type", ""),
            "media_name": (media_info or {}).get("name", "")}


def accept_conversation(conv_id: int, uid: int) -> bool:
    conv = db.one("SELECT * FROM conversations WHERE id=%s", (int(conv_id),))
    if not conv or int(uid) not in (int(conv["user_a"]), int(conv["user_b"])):
        return False
    db.execute("UPDATE conversations SET conv_status='inbox', accepted_at=NOW() WHERE id=%s", (int(conv_id),))
    return True


def decline_conversation(conv_id: int, uid: int) -> bool:
    conv = db.one("SELECT * FROM conversations WHERE id=%s", (int(conv_id),))
    if not conv or int(uid) not in (int(conv["user_a"]), int(conv["user_b"])):
        return False
    if conv.get("conv_status") == "request":
        db.execute("UPDATE conversations SET conv_status='declined' WHERE id=%s", (int(conv_id),))
    return True


def message_preview(m: dict | None) -> str:
    if not m:
        return "还没有消息，打个招呼吧"
    content = str(m.get("content") or "").strip()
    mt = m.get("media_type") or ""
    tag = {"image": "[图片]", "gif": "[动图]", "video": "[视频]"}.get(mt, "")
    if content and tag:
        return f"{tag} {content}"[:90]
    if content:
        return content.replace("\n", " ")[:90]
    return tag or "…"


def request_unread_count(uid: int) -> int:
    uid = int(uid)
    rows = db.query("SELECT id, user_a, user_b, request_by FROM conversations WHERE conv_status='request'")
    n = 0
    for c in rows:
        if int(c["user_a"]) in (uid,) or int(c["user_b"]) in (uid,):
            if int(c.get("request_by") or 0) != uid:
                n += 1
    return n


def unread_snapshot(uid: int) -> dict:
    uid = int(uid)
    msgs = int(db.scalar("SELECT COUNT(*) FROM messages m JOIN conversations c ON c.id=m.conversation_id "
                         "WHERE m.recipient_id=%s AND m.read_at IS NULL AND c.conv_status='inbox'", (uid,)) or 0)
    notes = int(db.scalar("SELECT COUNT(*) FROM notifications WHERE user_id=%s AND is_read=0", (uid,)) or 0)
    reqs = request_unread_count(uid)
    last_note = db.one("SELECT id, type, text, url FROM notifications WHERE user_id=%s ORDER BY id DESC LIMIT 1", (uid,)) or {}
    last_msg = db.one("SELECT m.id, m.sender_id, m.content, m.media_type, u.username, u.display_name FROM messages m "
                      "JOIN conversations c ON c.id=m.conversation_id JOIN users u ON u.id=m.sender_id "
                      "WHERE m.recipient_id=%s AND m.read_at IS NULL AND c.conv_status='inbox' ORDER BY m.id DESC LIMIT 1", (uid,)) or {}
    return {
        "notifications": notes, "messages": msgs, "requests": reqs,
        "last_notification_id": int(last_note.get("id") or 0),
        "last_notification_text": str(last_note.get("text") or ""),
        "last_notification_url": str(last_note.get("url") or ""),
        "last_message_id": int(last_msg.get("id") or 0),
        "last_message_text": message_preview(last_msg) if last_msg else "",
        "last_message_from": str(last_msg.get("username") or ""),
        "server_time": datetime.now().isoformat(timespec="seconds"),
    }


# ============================================================ scheduled posts
def publish_due_scheduled() -> int:
    """把到点的定时帖子改为发布。返回发布数量。"""
    now_local = datetime.now()
    rows = db.query("SELECT * FROM posts WHERE status='scheduled' AND scheduled_at IS NOT NULL AND scheduled_at <= %s ORDER BY scheduled_at ASC", (now_local,))
    count = 0
    for p in rows:
        pid = int(p["id"])
        db.execute(
            "UPDATE posts SET status='published', published_at=COALESCE(published_at, scheduled_at, %s), updated_at=%s WHERE id=%s AND status='scheduled'",
            (now_local, now_local, pid),
        )
        count += 1
        try:
            slug = p.get("slug") or ""
            url = "/post/" + slug
            # 通知被引用/被提及的人
            if p.get("quote_post_id"):
                q = db.one("SELECT user_id FROM posts WHERE id=%s", (int(p["quote_post_id"]),))
                if q and int(q["user_id"]) != int(p["user_id"]):
                    db.execute("INSERT INTO notifications (user_id, actor_id, type, text, url) VALUES (%s,%s,'quote',%s,%s)",
                               (int(q["user_id"]), int(p["user_id"]), f"有人定时引用了你的帖子《{p.get('title') or ''}》", url))
            names = set(re.findall(r"@([A-Za-z0-9_]{2,24})", str(p.get("content") or "")))
            for uname in list(names)[:8]:
                u = db.one("SELECT id FROM users WHERE username=%s AND status='active'", (uname,))
                if u and int(u["id"]) != int(p["user_id"]):
                    db.execute("INSERT INTO notifications (user_id, actor_id, type, text, url) VALUES (%s,%s,'mention',%s,%s)",
                               (int(u["id"]), int(p["user_id"]), "有人在帖子里提到了你", url))
        except Exception:
            pass
    return count


def scheduler_loop(stop_event=None) -> None:
    while not (stop_event and stop_event.is_set()):
        try:
            publish_due_scheduled()
        except Exception:
            pass
        try:
            import moderation_flow
            moderation_flow.retry_due_ai_posts(limit=2)
        except Exception:
            pass
        time.sleep(15)


def parse_schedule_input(raw: str) -> datetime | None:
    s = str(raw or "").strip().replace(" ", "T")
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None
