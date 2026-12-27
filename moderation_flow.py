"""AI 审核不可用 → 转人工复核后的重试流程。

- AI 服务不可用（连接失败/超时/返回格式异常）时，帖子进入 pending 并记录 [error]/[fallback]。
- 管理员可随时点击「让 AI 重试」，立刻重新调用审核模型。
- 若 5 分钟内无人处理，后台线程自动再次调用 AI 审核（失败则继续顺延 5 分钟）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import db
import moderation

AUTO_RETRY_MINUTES = 5
_UNAVAILABLE_MARKERS = ("[error]", "[fallback]", "AI 审核异常，已转人工复核", "AI 审核暂时不可用", "AI 审核返回格式异常")
_LAST_LOOP = {"at": 0.0}


def is_ai_unavailable(post: dict | None) -> bool:
    """该待审核帖是否因为 AI 审核不可用（而不是 AI 主动标记）而转人工。"""
    if not post:
        return False
    if post.get("status") != "pending":
        return False
    note = str(post.get("review_note") or "")
    return any(m in note for m in _UNAVAILABLE_MARKERS)


def schedule_retry_if_needed(pid: int) -> None:
    """新写入/编辑后的待审帖若因 AI 不可用挂起，则设置 5 分钟后自动重试。"""
    try:
        row = db.one("SELECT id,status,review_note,ai_retry_after FROM posts WHERE id=%s", (pid,))
        if is_ai_unavailable(row) and not row.get("ai_retry_after"):
            db.execute(
                "UPDATE posts SET ai_retry_after=%s WHERE id=%s",
                (datetime.now() + timedelta(minutes=AUTO_RETRY_MINUTES), pid),
            )
    except Exception:
        pass


def _notify_author(post: dict, text: str) -> None:
    try:
        uid = int(post.get("user_id") or 0)
        if not uid:
            return
        author = db.one("SELECT id, role FROM users WHERE id=%s", (uid,))
        if not author or author.get("role") == "admin":
            return
        import webui
        from urllib.parse import quote as _quote
        slug = post.get("slug") or ""
        if str(post.get("kind") or "article") in ("short", "quote"):
            url = "/p/" + _quote(slug, safe="")
        else:
            url = webui.post_url(slug)
        db.execute(
            "INSERT INTO notifications (user_id, actor_id, type, text, url, created_at) VALUES (%s,%s,%s,%s,%s,NOW())",
            (uid, None, "audit", text[:290], url),
        )
    except Exception:
        pass


def retry_post_with_ai(pid: int, manual: bool = False) -> tuple[bool, str, dict]:
    """对一条待人工复核的帖子重新调用 AI 审核（三分类：pass / sensitive / flag）。

    pass：发布；sensitive：自动发布并打敏感标记，不转人工；flag：保留人工复核。
    返回 (ok, message, post_row)。ok=True 表示 AI 已给出最终结论。
    """
    post = db.one("SELECT * FROM posts WHERE id=%s", (int(pid),))
    if not post:
        return False, "帖子不存在", {}
    if post.get("status") != "pending":
        return False, "这条帖子当前不在待审核状态，无需重试", post
    now = datetime.now()
    title = str(post.get("title") or "").strip()
    content = str(post.get("content") or "").strip() or title
    rev = moderation.ai_review("post", title, content)
    source = str(rev.get("source") or "")
    tried = int(post.get("ai_retry_count") or 0) + 1
    if source in ("error", "fallback"):
        reason = str(rev.get("reason") or "").strip()[:180] or "AI 审核暂时不可用"
        note = f"{reason} [{source}]" + ("（人工重试仍不可用，已转人工复核，5 分钟后再自动重试）" if manual else "（自动重试仍不可用，5 分钟后再试）")
        db.execute(
            "UPDATE posts SET status='pending', review_status='flagged', review_note=%s, ai_retry_count=%s, ai_last_try_at=%s, ai_retry_after=%s, updated_at=NOW() WHERE id=%s",
            (note[:480], tried, now, now + timedelta(minutes=AUTO_RETRY_MINUTES), int(pid)),
        )
        return False, "AI 审核仍不可用，已继续保留在人工复核队列（5 分钟后再自动重试）", db.one("SELECT * FROM posts WHERE id=%s", (int(pid),))
    mod = moderation.interpret_post_review(rev)
    if mod["decision"] in ("pass", "sensitive"):
        sched_at = post.get("scheduled_at")
        make_scheduled = bool(sched_at and str(sched_at) > now.strftime("%Y-%m-%d %H:%M:%S"))
        new_status = "scheduled" if make_scheduled else "published"
        is_sens = 1 if mod["decision"] == "sensitive" else int(post.get("is_sensitive") or 0)
        tag = " · AI 重试标记敏感内容" if mod["decision"] == "sensitive" else " · AI 重试通过"
        note = mod["review_note"] + tag + (" · 到点自动发布" if make_scheduled else "")
        pub_at = post.get("published_at") if make_scheduled else (post.get("published_at") or now)
        db.execute(
            "UPDATE posts SET status=%s, review_status=%s, is_sensitive=%s, review_note=%s, published_at=%s, ai_retry_count=%s, ai_last_try_at=%s, ai_retry_after=NULL, updated_at=NOW() WHERE id=%s",
            (new_status, mod["review_status"], is_sens, note[:480], pub_at, tried, now, int(pid)),
        )
        if not make_scheduled:
            if mod["decision"] == "sensitive":
                _notify_author(post, f"你的帖子《{title or content[:24]}》AI 复核完成，已标记为敏感内容并发布")
            else:
                _notify_author(post, f"你的帖子《{title or content[:24]}》AI 复核通过，已发布")
        if mod["decision"] == "sensitive":
            msg = "AI 审核判定为敏感内容，" + ("已恢复定时发布并标记敏感" if make_scheduled else "已自动发布并标记敏感内容")
        else:
            msg = "AI 审核通过，" + ("已恢复定时发布" if make_scheduled else "帖子已发布")
        return True, msg, db.one("SELECT * FROM posts WHERE id=%s", (int(pid),))
    # 模型正常返回，但明确判定为违规/需人工复核：结束自动重试，等待人工处理
    note = mod["review_note"] + "（AI 已重试并标记，等待人工复核）"
    db.execute(
        "UPDATE posts SET status='pending', review_status='flagged', review_note=%s, ai_retry_count=%s, ai_last_try_at=%s, ai_retry_after=NULL, updated_at=NOW() WHERE id=%s",
        (note[:480], tried, now, int(pid)),
    )
    return True, "AI 审核已重试成功，判定为需要人工复核：" + str(rev.get("reason") or "")[:120], db.one("SELECT * FROM posts WHERE id=%s", (int(pid),))


def retry_due_ai_posts(limit: int = 2) -> int:
    """后台轮询：处理到期的自动重试（以及旧数据里没有 ai_retry_after 的 AI 不可用帖）。"""
    handled = 0
    try:
        now = datetime.now()
        rows = db.query(
            "SELECT id, updated_at FROM posts WHERE status='pending' AND ("
            " (ai_retry_after IS NOT NULL AND ai_retry_after <= %s)"
            " OR (ai_retry_after IS NULL AND (review_note LIKE %s OR review_note LIKE %s OR review_note LIKE %s OR review_note LIKE %s) AND updated_at <= %s)"
            ") ORDER BY COALESCE(ai_retry_after, updated_at) ASC LIMIT %s",
            (now, "%[error]%", "%[fallback]%", "%AI 审核异常，已转人工复核%", "%AI 审核暂时不可用%", now - timedelta(minutes=AUTO_RETRY_MINUTES), limit),
        )
        for r in rows:
            pid = int(r["id"])
            row = db.one("SELECT * FROM posts WHERE id=%s", (pid,))
            if not is_ai_unavailable(row):
                continue
            retry_post_with_ai(pid, manual=False)
            handled += 1
    except Exception:
        pass
    return handled
