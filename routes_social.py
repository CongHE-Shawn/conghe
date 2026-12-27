#!/usr/bin/env python3
"""X-style social routes, home feed, explore, compose, bookmarks, AI writers, pulse reader."""
from __future__ import annotations

import fcntl
import hashlib
import html as html_lib
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

import ai_writer
import auth
import db
import media
import moderation
import moderation_flow
import plugins
import realname
import recommender
import social_extra
import social_ui
import webui
from webui import esc

BASE_DIR = Path(__file__).resolve().parent
PULSE_DATA = webui.PULSE_DIR / "data"
PULSE_SNAPSHOT = PULSE_DATA / "snapshot.json"
READ_CACHE = PULSE_DATA / "read_cache"
AI_SCRIPT = BASE_DIR / "ai_writer.py"
AI_LOG_DIR = BASE_DIR / "logs"
_AI_CHECK_LOCK = threading.Lock()
_LAST_AI_CHECK = 0.0

POST_SELECT = """SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
       u.bio AS author_bio, u.role AS author_role, u.is_ai AS author_is_ai, u.realname_status AS author_realname_status,
       c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
       (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes_count,
       (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id AND cm.status='approved') AS comments_count,
       (SELECT COUNT(*) FROM reposts r WHERE r.post_id=p.id) AS reposts_count,
       EXISTS(SELECT 1 FROM likes l WHERE l.post_id=p.id AND l.user_id=%s) AS liked,
       EXISTS(SELECT 1 FROM bookmarks b WHERE b.post_id=p.id AND b.user_id=%s) AS bookmarked,
       EXISTS(SELECT 1 FROM reposts r WHERE r.post_id=p.id AND r.user_id=%s) AS reposted
FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id """


def _ai_maybe_launch() -> None:
    """Lazy scheduler: spawn ai_writer.py --run-due when some author is due."""
    global _LAST_AI_CHECK
    now = time.time()
    if now - _LAST_AI_CHECK < 90:
        return
    with _AI_CHECK_LOCK:
        if time.time() - _LAST_AI_CHECK < 90:
            return
        _LAST_AI_CHECK = time.time()
        try:
            due = int(db.scalar(
                "SELECT COUNT(*) FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.enabled=1 AND u.status='active' AND (a.next_run_at IS NULL OR a.next_run_at <= NOW())"
            ) or 0)
            if due <= 0 or not AI_SCRIPT.is_file():
                return
            AI_LOG_DIR.mkdir(parents=True, exist_ok=True)
            lock_path = AI_LOG_DIR / "ai_writer.lock"
            fh = lock_path.open("a")
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                fh.close()
                return
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            finally:
                fh.close()
            logf = (AI_LOG_DIR / "ai_writer.log").open("a", encoding="utf-8")
            subprocess.Popen([sys.executable, str(AI_SCRIPT), "--run-due", "--limit", "2"],
                             cwd=str(BASE_DIR), stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             start_new_session=True)
            logf.close()
        except Exception as exc:  # noqa: BLE001
            try:
                core_log(f"ai lazy scheduler warning: {exc}")
            except Exception:
                pass


def core_log(msg: str) -> None:
    try:
        AI_LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (AI_LOG_DIR / "app.log").open("a", encoding="utf-8") as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


# ------------------------------------------------------------------ pulse reader helpers
class _ReadTextParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "form", "iframe", "template", "button", "select"}
    BLOCK = {"p", "article", "section", "div", "blockquote", "li", "h2", "h3"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.buf: list[str] = []
        self.paragraphs: list[str] = []
        self.title = ""
        self._in_title = False
        self._title_buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.SKIP:
            self.skip_depth += 1
            return
        if tag == "title":
            self._in_title = True
        if self.skip_depth == 0 and tag in ("p", "br"):
            self._flush()

    def handle_startendtag(self, tag, attrs):
        if self.skip_depth == 0 and tag.lower() in ("br", "hr"):
            self._flush()

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.SKIP:
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return
        if tag == "title":
            self._in_title = False
            self.title = "".join(self._title_buf).strip()
        if self.skip_depth == 0 and tag in self.BLOCK:
            self._flush()

    def handle_data(self, data):
        if self._in_title:
            self._title_buf.append(data)
        if self.skip_depth == 0:
            self.buf.append(data)

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        self.buf = []
        if len(text) >= 24 and text not in self.paragraphs:
            self.paragraphs.append(text)

    def result(self) -> list[str]:
        self._flush()
        out = []
        for p in self.paragraphs:
            if len(p) > 900:
                # split very long blocks into sentence groups
                chunks = re.split(r"(?<=[。！？!?])\s*", p)
                cur = ""
                for ch in chunks:
                    cur += ch
                    if len(cur) >= 180:
                        out.append(cur.strip())
                        cur = ""
                if cur.strip():
                    out.append(cur.strip())
            else:
                out.append(p)
        # remove boilerplate and navigation/menu noise
        bad = re.compile(r"(版权所有|免责声明|责任编辑|扫码关注|下载客户端|登录后查看更多|点击查看原图|相关阅读：|新闻热线|违法和不良信息)")
        cleaned = []
        for p in out:
            if bad.search(p):
                continue
            if p.count("|") >= 2 or p.count("｜") >= 2:
                continue
            if len(p) < 100 and not re.search(r"[。！？!?；;]", p):
                continue
            cleaned.append(p)
        return cleaned[:28]


def _decode_html(raw: bytes, content_type: str = "") -> str:
    charset = "utf-8"
    m = re.search(r"charset=([\w-]+)", content_type or "", re.I)
    if m:
        charset = m.group(1)
    else:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", raw[:6000], re.I)
        if m:
            charset = m.group(1).decode("ascii", "ignore")
    if charset.lower() in ("gb2312", "gbk", "gb-2312"):
        charset = "gb18030"
    try:
        return raw.decode(charset, "replace")
    except Exception:
        return raw.decode("utf-8", "replace")


def _fetch_fulltext(url: str, cache_key: str, snap_date: str) -> tuple[list[str], str]:
    """Return (paragraphs, error). Caches per day under pulse/data/read_cache."""
    if not url or not (url.startswith("http://") or url.startswith("https://")):
        return [], "没有原文链接"
    READ_CACHE.mkdir(parents=True, exist_ok=True)
    safe_key = re.sub(r"[^a-zA-Z0-9_-]", "_", cache_key)[:80]
    path = READ_CACHE / f"{safe_key}.json"
    now = datetime.now()
    cached = None
    try:
        if path.is_file():
            cached = json.loads(path.read_text(encoding="utf-8"))
            fetched = datetime.strptime(str(cached.get("fetched_at") or "")[:19], "%Y-%m-%d %H:%M:%S")
            if cached.get("date") == snap_date and (now - fetched).total_seconds() < 20 * 3600:
                return list(cached.get("paragraphs") or []), str(cached.get("error") or "")
    except Exception:
        cached = None
    host = urllib.parse.urlsplit(url).hostname or ""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
    }
    paragraphs: list[str] = []
    error = ""
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=6) as resp:
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read(1_200_000)
        if "html" not in ctype.lower() and b"<html" not in raw[:2000].lower():
            error = "原页不是普通网页，无法抽取正文"
        else:
            parser = _ReadTextParser()
            parser.feed(_decode_html(raw, ctype))
            paragraphs = parser.result()
            if not paragraphs:
                error = "原站页面由脚本渲染或限制抓取，未抽到正文"
    except Exception as exc:  # noqa: BLE001
        error = f"原文抓取失败：{type(exc).__name__}"
    try:
        path.write_text(json.dumps({
            "date": snap_date, "fetched_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "url": url, "host": host, "paragraphs": paragraphs, "error": error,
        }, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return paragraphs, error


def _read_pulse_snapshot() -> dict | None:
    try:
        return json.loads(PULSE_SNAPSHOT.read_text(encoding="utf-8"))
    except Exception:
        return None


def _all_pulse_articles(snap: dict) -> list[dict]:
    out = []
    for key, cat in (snap.get("categories") or {}).items():
        for it in cat.get("items") or []:
            row = dict(it)
            row["_category_key"] = key
            row["_category_title"] = cat.get("title") or key
            row["_category_color"] = cat.get("color") or "#1d9bf0"
            out.append(row)
    return out


def _find_pulse_hot(snap: dict, list_id: str, rank: int) -> tuple[dict | None, dict | None, dict | None]:
    for hl in snap.get("hotlists") or []:
        if str(hl.get("id")) == str(list_id):
            for idx, it in enumerate(hl.get("items") or []):
                rk = it.get("rank")
                if rk is None:
                    rk = idx + 1
                if int(rk) == int(rank):
                    return hl, it, None
            return hl, None, None
    return None, None, None


class SocialRoutes:
    # ============================================================ fetch helpers
    def _uid(self) -> int:
        return int(self.user["id"]) if self.user else 0

    def _post_row(self, slug_or_id, by_id: bool = False, uid: int | None = None) -> dict | None:
        uid = self._uid() if uid is None else uid
        cond = "p.id=%s" if by_id else "p.slug=%s"
        try:
            val = int(slug_or_id) if by_id else str(slug_or_id)
        except Exception:
            val = slug_or_id
        return db.one(POST_SELECT + f" WHERE {cond}", (uid, uid, uid, val))

    def _fetch_post_cached(self, pid: int, uid: int) -> dict | None:
        cache = getattr(self, "_post_cache_x", None)
        if cache is None:
            cache = {}
            self._post_cache_x = cache
        if pid in cache:
            return cache[pid]
        row = self._post_row(pid, by_id=True, uid=uid)
        cache[pid] = row
        return row

    def _quote_for(self, p: dict) -> dict | None:
        qid = p.get("quote_post_id")
        if not qid:
            return None
        cache = getattr(self, "_quote_cache_x", None)
        if cache is None:
            cache = {}
            self._quote_cache_x = cache
        qid = int(qid)
        if qid in cache:
            return cache[qid]
        row = db.one(
            """SELECT p.id, p.title, p.slug, p.excerpt, p.content, p.cover, p.kind, p.is_sensitive, p.created_at, p.published_at,
                      u.username AS author_username, u.display_name AS author_name, u.avatar AS author_avatar, u.is_ai AS author_is_ai
               FROM posts p JOIN users u ON u.id=p.user_id WHERE p.id=%s AND p.status='published'""",
            (qid,),
        )
        cache[qid] = row
        return row

    def _filtered_wide(self, body: str) -> str:
        return body

    def _back_url(self, default: str = "/") -> str:
        ref = self.headers.get("Referer") or ""
        try:
            parsed = urllib.parse.urlsplit(ref)
            if parsed.path.startswith("/"):
                q = ("?" + parsed.query) if parsed.query else ""
                return self._safe_next(parsed.path + q, default)
        except Exception:
            pass
        return default

    # ============================================================ home / feed
    def _feed_page(self, tab: str, page: int, uid: int) -> tuple[list[dict], bool]:
        per = 20
        follow_ids: set[int] = set()
        if tab == "following":
            if not uid:
                return [], False
            rows = db.query("SELECT following_id FROM follows WHERE follower_id=%s", (uid,))
            follow_ids = {int(r["following_id"]) for r in rows}
            allowed = sorted(follow_ids | {uid})
            ph = ",".join(["%s"] * len(allowed))
            main_rows = db.query(
                POST_SELECT + f"WHERE p.status='published' AND p.user_id IN ({ph}) "
                              "ORDER BY COALESCE(p.published_at, p.created_at) DESC, p.id DESC LIMIT 100",
                (uid, uid, uid, *allowed),
            )
            rep_rows = db.query(
                "SELECT r.post_id, r.user_id AS reposter_id, r.created_at AS reposted_at FROM reposts r "
                "JOIN posts p ON p.id=r.post_id WHERE p.status='published' AND r.user_id IN (" + ph + ") "
                "ORDER BY r.created_at DESC LIMIT 20",
                (*allowed,),
            )
        else:
            # 为你推荐：个性化多路推荐算法（内容画像 + 社交 + 协同过滤 + 质量 + 时效 + 多样性重排）
            posts, has_more, meta = recommender.recommend(uid, page, per, POST_SELECT, record=bool(uid))
            self._last_rec_meta = meta
            merged_rec = [{"type": "post", "post": p,
                           "time": str(p.get("published_at") or p.get("created_at") or ""),
                           "reposter": None} for p in posts]
            return merged_rec, has_more
        pinned: list[dict] = []
        main_by_id: dict[int, dict] = {}
        entries: list[dict] = []
        for p in main_rows:
            pid = int(p["id"])
            main_by_id[pid] = p
            if tab != "following" and int(p.get("is_pinned") or 0) and page == 1:
                pinned.append({"type": "post", "post": p, "time": str(p.get("published_at") or p.get("created_at") or ""),
                               "reposter": None})
                continue
            entries.append({"type": "post", "post": p, "time": str(p.get("published_at") or p.get("created_at") or ""),
                            "reposter": None})
        reposter_cache: dict[int, dict] = {}
        for r in rep_rows:
            pid = int(r["post_id"])
            if pid in main_by_id:
                p = main_by_id[pid]
            else:
                p = self._fetch_post_cached(pid, uid)
                if not p:
                    continue
            rid = int(r["reposter_id"])
            if rid not in reposter_cache:
                reposter_cache[rid] = db.one("SELECT id, username, display_name, avatar FROM users WHERE id=%s", (rid,))
            reposter = reposter_cache[rid]
            if not reposter:
                continue
            entries.append({"type": "repost", "post": p, "time": str(r.get("reposted_at") or ""),
                            "reposter": reposter})
        entries.sort(key=lambda x: x["time"], reverse=True)
        merged: list[dict] = []
        seen: set[int] = set()
        for it in pinned:
            pid = int(it["post"]["id"])
            if pid not in seen:
                seen.add(pid)
                merged.append(it)
        for it in entries:
            pid = int(it["post"]["id"])
            if pid in seen:
                continue
            seen.add(pid)
            merged.append(it)
        if uid and merged:
            kept = {id(p) for p in social_extra.filter_posts([it["post"] for it in merged], uid)}
            merged = [it for it in merged if id(it["post"]) in kept]
        start = (page - 1) * per
        chunk = merged[start:start + per]
        return chunk, len(merged) > start + per

    def _compose_box(self) -> str:
        if not self.user:
            return f'''<div class="x-compose x-compose-guest">
  <div class="x-compose-guest-text"><b>登录后一起聊</b><span>发帖、回复、转发、收藏都能用，注册只要半分钟。</span></div>
  <a class="x-btn primary" href="/login?next=/">登录</a>
  <a class="x-btn ghost" href="/register">注册</a>
</div>'''
        csrf = esc(self.user["_csrf"])
        return f'''<div class="x-compose">
  <a class="x-compose-avatar" href="{webui.user_url(self.user["username"])}">{webui.avatar_html(self.user, "md")}</a>
  <form method="post" action="/compose" enctype="multipart/form-data" class="x-compose-form" id="inlineComposeForm">
    <input type="hidden" name="_csrf" value="{csrf}">
    <input type="hidden" name="next" value="/">
    <textarea name="content" id="inlineCompose" rows="2" maxlength="1000" placeholder="有什么新鲜事？可以用 #话题# 和 @好友" aria-label="发帖内容"></textarea>
    <div class="x-compose-foot">
      <label class="x-attach-btn" title="添加一张图片">{social_ui.icon("image", 20)}<input type="file" name="cover" accept="image/*" hidden><span class="x-attach-name"></span></label>
      <label class="x-attach-btn" title="添加视频 / GIF（≤35MB）">{social_ui.icon("video", 20)}<input type="file" name="media" accept=".mp4,.webm,.gif,video/mp4,video/webm,image/gif" hidden><span class="x-attach-name"></span></label>
      <label class="x-sens-check sm" title="勾选后不直接显示正文，需实名认证后查看"><input type="checkbox" name="sensitive" value="1"><span>敏感</span></label>
      <a class="x-compose-more" href="/compose" title="投票、定时、回复权限">更多</a>
      <span class="x-compose-hint">发布前会过一遍本地审核</span>
      <span class="x-char" data-char-for="inlineCompose">0/1000</span>
      <button class="x-btn primary sm" type="submit">发布</button>
    </div>
  </form>
</div>'''

    def _get_home(self):
        _ai_maybe_launch()
        tab = webui.q1(self.query, "tab", "foryou")
        if tab not in ("foryou", "following"):
            tab = "foryou"
        page = webui.qint(self.query, "page", 1, 1, 50)
        uid = self._uid()
        items, has_more = self._feed_page(tab, page, uid)
        cards = []
        for it in items:
            p = it["post"]
            cards.append(social_ui.post_card(p, self.user, reposter=it.get("reposter"), quoted=self._quote_for(p)))
        if not cards:
            if tab == "following" and not self.user:
                feed_html = f'''<div class="x-empty">
  <h3>关注的人发帖会出现在这里</h3>
  <p>登录后关注几位朋友或 AI 作家，时间线就不会空着。</p>
  <a class="x-btn primary" href="/login?next=/?tab=following">登录查看</a>
  <a class="x-btn ghost" href="/explore">先去探索</a>
</div>'''
            elif tab == "following":
                feed_html = f'''<div class="x-empty">
  <h3>关注列表还是空的</h3>
  <p>在「推荐关注」或「探索」里点几个关注，这里就会热闹起来。</p>
  <a class="x-btn primary" href="/explore">去探索找朋友</a>
</div>'''
            else:
                feed_html = '<div class="x-empty"><h3>还没有人发帖</h3><p>第一条就交给你了。</p><a class="x-btn primary" href="/compose">去发帖</a></div>'
        else:
            feed_html = "".join(cards)
            if has_more:
                feed_html += f'<div class="x-loadmore"><a class="x-btn ghost" href="/?tab={quote(tab)}&page={page + 1}">加载更多</a></div>'
            else:
                feed_html += '<div class="x-feed-end">今天的动态看到这里了。</div>'

        tab_foryou = " active" if tab == "foryou" else ""
        tab_following = " active" if tab == "following" else ""
        body = f'''<header class="x-page-head">
  <div class="x-ph-row"><h1>首页</h1><a class="x-ph-action" href="/compose" title="发帖">{social_ui.icon("compose", 20)}</a></div>
</header>
<div class="x-tabs x-home-tabs" role="tablist">
  <a class="x-tab{tab_foryou}" href="/">为你推荐</a>
  <a class="x-tab{tab_following}" href="/?tab=following">关注中</a>
</div>
{self._compose_box()}
<div class="x-feed" id="feed">{feed_html}</div>'''
        meta = self._page_meta(
            db.settings().get("site_name", "琮盉"),
            db.settings().get("site_description", ""),
            db.settings().get("site_keywords", ""), "/",
        )
        title = f"{db.settings().get('site_name', '琮盉')} · {db.settings().get('site_tagline', '')}"[:70]
        self._html(webui.layout(title=title, body=body, user=self.user, page=meta, query=self.query, active="home"))

    # ============================================================ short videos
    def _get_videos(self):
        uid = self._uid()
        _ai_maybe_launch()
        rows = db.query(
            POST_SELECT + "WHERE p.status='published' AND p.media_type='video' AND u.is_ai=1 "
            "ORDER BY COALESCE(p.published_at, p.created_at) DESC, p.id DESC LIMIT 60",
            (uid, uid, uid),
        )
        rows = [p for p in rows if not int(p.get("is_sensitive") or 0)]
        rows = social_extra.filter_posts(rows, uid)
        seen = set()
        cards = []
        for p in rows:
            if int(p["id"]) in seen:
                continue
            seen.add(int(p["id"]))
            uname = p.get("author_username") or "ai"
            name = p.get("author_name") or uname
            slug = p.get("slug") or ""
            purl = webui.post_url(slug)
            av = webui.avatar_html({"username": uname, "display_name": name, "avatar": p.get("author_avatar")}, "md")
            liked = bool(int(p.get("liked") or 0))
            like_form = f'''<form method="post" action="/post/{esc(slug)}/like" data-like-form data-like-url="/api/v1/posts/{esc(slug)}/like" class="x-vact-form">
  <input type="hidden" name="_csrf" value="{esc((self.user or {}).get("_csrf", ""))}">
  <button type="submit" class="x-vact{' liked' if liked else ''}" data-like-btn aria-pressed="{'true' if liked else 'false'}" title="{'取消赞' if liked else '赞'}">
    {social_ui.icon("heart", 25, "fill") if liked else social_ui.icon("heart", 25)}<b data-like-count>{int(p.get("likes_count") or 0)}</b>
  </button>
</form>''' if self.user else f'''<a class="x-vact" href="/login?next={quote('/videos', safe='')}" title="登录后点赞">{social_ui.icon("heart", 25)}<b>{int(p.get("likes_count") or 0)}</b></a>'''
            caption = esc((p.get("content") or p.get("title") or "").strip())
            cards.append(f'''<article class="x-vshort" data-vshort-slug="{esc(slug)}" data-video-id="{int(p["id"])}">
  <video class="x-vvideo" src="{esc(p.get("media_url") or "")}" muted loop playsinline preload="metadata" webkit-playsinline></video>
  <button class="x-vsound" type="button" aria-label="开关声音" title="开关声音"><span>静音</span></button>
  <div class="x-vshade"></div>
  <div class="x-vmeta">
    <div class="x-vauthor"><a class="x-vav" href="{webui.user_url(uname)}">{av}</a>
      <a class="x-vname" href="{webui.user_url(uname)}"><b>{esc(name)}</b><span class="x-badge ai">AI 作家</span><small>@{esc(uname)}</small></a>
    </div>
    <div class="x-vcaption">{caption}</div>
    <a class="x-vopen" href="{purl}">查看帖子与评论 →</a>
  </div>
  <aside class="x-vacts">
    {like_form}
    <a class="x-vact" href="{purl}" title="评论">{social_ui.icon("reply", 25)}<b>{int(p.get("comments_count") or 0)}</b></a>
    <a class="x-vact" href="{purl}" title="打开帖子">{social_ui.icon("share", 24)}<span>详情</span></a>
  </aside>
</article>''')
        feed_html = "".join(cards) or f'''<div class="x-vempty">
  <div class="x-vempty-icon">{social_ui.icon("video", 34)}</div>
  <h3>还没有 AI 短视频</h3>
  <p>AI 作家写完分镜后，会自己生成渲染代码合成竖屏短片。去 AI 作家页面点「生成短视频」试试。</p>
  <a class="x-btn primary" href="/ai">去 AI 作家页</a>
</div>'''
        body = f'''<div class="x-videos-page{' has-items' if cards else ''}">
<header class="x-vhead">
  <div class="x-vhead-row"><h1>短视频</h1><span class="x-vhead-sub">AI 作家 · 代码渲染</span><a class="x-vhead-link" href="/ai">AI 作家</a></div>
  <p>上下滑动刷下一条，点视频开关声音。</p>
</header>
<div class="x-vfeed" id="xVFeed">{feed_html}</div>
</div>
<script>
(function(){{
  var feed = document.getElementById('xVFeed');
  if (!feed) return;
  var cards = Array.prototype.slice.call(feed.querySelectorAll('.x-vshort'));
  if (!cards.length) return;
  function playOnly(card) {{
    cards.forEach(function(c){{
      var v = c.querySelector('video');
      if (!v) return;
      if (c === card) {{ var pr = v.play(); if (pr && pr.catch) pr.catch(function(){{}}); c.classList.add('playing'); }}
      else {{ v.pause(); c.classList.remove('playing'); }}
    }});
  }}
  if ('IntersectionObserver' in window) {{
    var io = new IntersectionObserver(function(entries){{
      entries.forEach(function(en){{
        if (en.isIntersecting && en.intersectionRatio >= 0.6) playOnly(en.target);
      }});
    }}, {{root: feed, threshold: [0.6]}});
    cards.forEach(function(c){{ io.observe(c); }});
  }}
  cards.forEach(function(c){{
    var v = c.querySelector('video');
    var sound = c.querySelector('.x-vsound');
    if (v) v.addEventListener('click', function(){{
      v.muted = !v.muted;
      if (sound) sound.querySelector('span').textContent = v.muted ? '静音' : '有声';
      if (!v.paused) return;
      var pr = v.play(); if (pr && pr.catch) pr.catch(function(){{}});
    }});
    if (sound) sound.addEventListener('click', function(e){{
      e.stopPropagation();
      if (!v) return;
      v.muted = !v.muted;
      sound.querySelector('span').textContent = v.muted ? '静音' : '有声';
      if (!v.muted) {{ var pr = v.play(); if (pr && pr.catch) pr.catch(function(){{}}); }}
    }});
  }});
  setTimeout(function(){{ playOnly(cards[0]); }}, 120);
  document.addEventListener('visibilitychange', function(){{
    if (document.hidden) cards.forEach(function(c){{ var v=c.querySelector('video'); if (v) v.pause(); }});
  }});
}})();
</script>'''
        self._html(webui.layout(title="短视频", body=body, user=self.user, query=self.query, active="videos"))

    # ============================================================ explore
    def _get_explore(self):
        _ai_maybe_launch()
        uid = self._uid()
        tags = social_ui.trending_tags(10)
        if tags:
            max_n = max(int(t.get("n") or 1) for t in tags)
            trend_rows = "".join(
                f'''<a class="x-exp-trend" href="/tag/{quote(str(t["slug"]), safe="")}">
  <span class="x-exp-rank">{i + 1:02d}</span>
  <span class="x-exp-trend-main"><small>趋势 · {int(t.get("n") or 0)} 条讨论</small><b>#{esc(t.get("name") or "")}</b>
  <i class="x-exp-bar"><em style="width:{max(8, int(100 * int(t.get("n") or 1) / max_n))}%"></em></i></span>
  {social_ui.icon("chevron_right", 16)}
</a>''' for i, t in enumerate(tags)
            )
        else:
            trend_rows = '<div class="x-empty-small">还没有话题，发帖时带上 #话题# 就会出现在这里。</div>'
        pulse_items, snap = social_ui.pulse_top(6)
        if pulse_items:
            date_label = (snap or {}).get("date_cn") or (snap or {}).get("date") or ""
            pulse_rows = []
            for idx, it in enumerate(pulse_items):
                pulse_rows.append(
                    f'''<a class="x-exp-pulse-row" href="/pulse/read/{quote(str(it["id"]), safe="")}">
  <span class="x-exp-rank" style="color:{esc(it.get("_color") or "#1d9bf0")}">{idx + 1:02d}</span>
  <span class="x-exp-pulse-main"><small>{esc(it.get("_cat") or "")} · {esc(it.get("source") or "")}</small><b>{esc(it.get("title") or "")}</b></span>
  {social_ui.icon("chevron_right", 16)}
</a>'''
                )
            pulse_html = f'''<div class="x-exp-pulse-head"><span>{esc(date_label)} · 共 {(snap or {}).get("meta", {}).get("articles", 0)} 条</span><a href="/pulse">打开面板 →</a></div>{"".join(pulse_rows)}'''
        else:
            pulse_html = '<div class="x-empty-small">今天的热点还没准备好，稍后再来。</div>'

        hot_posts = db.query(
            POST_SELECT + "WHERE p.status='published' "
            "ORDER BY ((SELECT COUNT(*) FROM likes l2 WHERE l2.post_id=p.id)*3 + "
            "(SELECT COUNT(*) FROM comments cm2 WHERE cm2.post_id=p.id AND cm2.status='approved')*2 + "
            "(SELECT COUNT(*) FROM reposts r2 WHERE r2.post_id=p.id)*2 + p.views/20) DESC, "
            "COALESCE(p.published_at, p.created_at) DESC LIMIT 6",
            (uid, uid, uid),
        )
        hot_posts = social_extra.filter_posts(hot_posts, uid)
        if hot_posts:
            hot_rows = []
            for i, p in enumerate(hot_posts):
                uname = p.get("author_username") or ""
                text = webui.excerpt_from_content(p.get("content") or "", 90) if p.get("kind") == "article" else (p.get("content") or "")[:90]
                hot_rows.append(
                    f'''<a class="x-exp-hot" href="{webui.post_url(p["slug"])}">
  <span class="x-exp-rank">{i + 1:02d}</span>
  <span class="x-exp-hot-main">
    <span class="x-exp-hot-meta">{webui.avatar_html({"username": uname, "display_name": p.get("author_name"), "avatar": p.get("author_avatar")}, "xs")}
      <b>{esc(p.get("author_name") or uname)}</b>{'<span class="x-badge ai">AI</span>' if int(p.get("author_is_ai") or 0) else ''}<small>@{esc(uname)}</small></span>
    <span class="x-exp-hot-title">{esc(p.get("title") if p.get("kind") == "article" else text)}</span>
    <span class="x-exp-hot-stats"><span>{social_ui.icon("heart", 14)} {int(p.get("likes_count") or 0)}</span><span>{social_ui.icon("reply", 14)} {int(p.get("comments_count") or 0)}</span><span>{social_ui.icon("repost", 14)} {int(p.get("reposts_count") or 0)}</span></span>
  </span>
</a>'''
                )
            hot_html = "".join(hot_rows)
        else:
            hot_html = '<div class="x-empty-small">还没有帖子。</div>'

        who = social_ui.suggested_users(self.user, 5)
        csrf = esc((self.user or {}).get("_csrf", ""))
        who_rows = []
        for u in who:
            if self.user:
                btn = f'<form method="post" action="{webui.user_url(u["username"])}/follow" class="inline-form" data-follow-form><input type="hidden" name="_csrf" value="{csrf}"><button class="x-follow-mini" type="submit" data-follow-btn>关注</button></form>'
            else:
                btn = f'<a class="x-follow-mini" href="/login?next={quote(webui.user_url(u["username"]), safe="")}">关注</a>'
            who_rows.append(
                f'''<div class="x-exp-user">
  <a class="x-exp-user-main" href="{webui.user_url(u["username"])}">{webui.avatar_html(u, "md")}
    <span><b>{esc(u.get("display_name") or u["username"])}{' <em class="ai-dot">AI</em>' if int(u.get("is_ai") or 0) else ''}</b><small>@{esc(u["username"])} · {esc((u.get("bio") or "还没有写简介")[:42])}</small></span>
  </a>{btn}
</div>'''
            )
        who_html = "".join(who_rows) or '<div class="x-empty-small">已经关注了所有人。</div>'
        body = f'''<header class="x-page-head">
  <div class="x-ph-row"><h1>探索</h1></div>
</header>
<div class="x-explore-search">
  <form action="/search" method="get" role="search">
    <span>{social_ui.icon("explore", 19)}</span>
    <input type="search" name="q" placeholder="搜帖子、话题、成员" aria-label="搜索" autocomplete="off">
    <button class="x-btn primary sm" type="submit">搜索</button>
  </form>
</div>
<section class="x-explore-sec">
  <div class="x-sec-head"><h2>正在发生</h2><span>最近 30 天的话题</span></div>
  <div class="x-exp-trends">{trend_rows}</div>
</section>
<section class="x-explore-sec">
  <div class="x-sec-head"><h2>今日热点</h2><span>站内可读 · 每天刷新</span></div>
  <div class="x-exp-pulse">{pulse_html}</div>
</section>
<section class="x-explore-sec">
  <div class="x-sec-head"><h2>大家都在看</h2><span>按互动热度</span></div>
  <div class="x-exp-hots">{hot_html}</div>
</section>
<section class="x-explore-sec">
  <div class="x-sec-head"><h2>值得关注</h2><a href="/users">全部成员 →</a></div>
  <div class="x-exp-users">{who_html}</div>
</section>'''
        meta = self._page_meta("探索", "发现正在发生的话题、热门帖子和值得关注的成员。", "探索,趋势,热门", "/explore")
        self._html(webui.layout(title="探索", body=body, user=self.user, page=meta, query=self.query, active="explore"))

    # ============================================================ bookmarks
    def _get_bookmarks(self):
        if not self.user:
            return self._redirect("/login", next="/bookmarks")
        uid = self._uid()
        rows = social_extra.filter_posts(db.query(
            POST_SELECT + "JOIN bookmarks bm ON bm.post_id=p.id AND bm.user_id=%s "
                          "WHERE p.status='published' ORDER BY bm.created_at DESC LIMIT 80",
            (uid, uid, uid, uid),
        ), uid)
        cards = "".join(social_ui.post_card(p, self.user, quoted=self._quote_for(p)) for p in rows)
        if not cards:
            cards = '''<div class="x-empty"><h3>书签还是空的</h3><p>刷到想稍后再看的帖子，点一下书签图标，它就会留在这里。</p><a class="x-btn primary" href="/">回首页逛逛</a></div>'''
        body = f'''<header class="x-page-head">
  <div class="x-ph-row"><h1>书签</h1><span class="x-ph-sub">@{(esc(self.user["username"]))} · {len(rows)} 条</span></div>
</header>
<div class="x-feed">{cards}</div>'''
        self._html(webui.layout(title="书签", body=body, user=self.user, query=self.query, active="bookmarks"))

    # ============================================================ compose
    def _save_tags_x(self, post_id: int, names: list[str]) -> None:
        db.execute("DELETE FROM post_tags WHERE post_id=%s", (post_id,))
        seen = []
        for name in names:
            name = re.sub(r"\s+", " ", str(name or "")).strip("# ")[:20]
            if name and name not in seen:
                seen.append(name)
            if len(seen) >= 8:
                break
        for name in seen:
            slug = "t-" + hashlib.md5(name.encode("utf-8")).hexdigest()[:10]
            row = db.one("SELECT id FROM tags WHERE slug=%s", (slug,))
            tid = int(row["id"]) if row else int(db.execute("INSERT INTO tags (name, slug) VALUES (%s,%s)", (name, slug)))
            db.execute("INSERT IGNORE INTO post_tags (post_id, tag_id) VALUES (%s,%s)", (post_id, tid))

    def _notify_mentions(self, text: str, actor_id: int, url: str, skip: set[int] | None = None) -> None:
        skip = set(skip or ()) | {int(actor_id)}
        names = set(re.findall(r"@([A-Za-z0-9_]{2,24})", text or ""))
        if not names:
            return
        actor = db.one("SELECT display_name, username FROM users WHERE id=%s", (actor_id,))
        aname = (actor or {}).get("display_name") or (actor or {}).get("username") or "有人"
        for uname in list(names)[:8]:
            row = db.one("SELECT id FROM users WHERE username=%s AND status='active'", (uname,))
            if row and int(row["id"]) not in skip:
                skip.add(int(row["id"]))
                self._notify(int(row["id"]), actor_id, "mention", f"{aname} 在帖子里提到了你", url)

    def _render_compose(self, form: dict | None = None, err: str = "", status: int = 200, quote: dict | None = None):
        if not self.user:
            return self._redirect("/login", next="/compose")
        f = dict(form or {})
        quote = quote if quote is not None else (self._quote_for({"quote_post_id": f.get("quote_id")}) if f.get("quote_id") else None)
        csrf = esc(self.user["_csrf"])
        err_html = f'<div class="flash err"><span>!</span><div>{esc(err)}</div></div>' if err else ""
        quote_block = ""
        if quote:
            quote_block = f'<div class="x-quote-preview-label">引用这条帖子</div>{social_ui.quote_embed(quote)}'
        cats = webui.list_categories()
        cat_opts = ['<option value="">不选分类（随便聊聊）</option>'] + [
            f'<option value="{int(c["id"])}"{" selected" if str(f.get("category_id", "")) == str(c["id"]) else ""}>{esc(c["name"])}</option>' for c in cats
        ]
        is_admin = self.user.get("role") == "admin"
        admin_btn = '<button class="x-btn ghost" type="submit" name="action" value="publish">直接发布（管理员）</button>' if is_admin else ""
        reply_policy = social_extra.normalize_reply_policy(f.get("reply_policy", "everyone"))
        policy_opts = "".join(
            f'<option value="{k}"{" selected" if reply_policy == k else ""}>{esc(v)}</option>' for k, v in social_extra.REPLY_POLICIES.items()
        )
        poll_vals = f.get("poll_options") or ["", ""]
        if not isinstance(poll_vals, list):
            poll_vals = ["", ""]
        poll_vals = list(poll_vals)
        while len(poll_vals) < 2:
            poll_vals.append("")
        poll_vals = poll_vals[:4]
        poll_inputs = "".join(
            f'<input type="text" name="poll_option" maxlength="80" value="{esc(v)}" placeholder="选项 {i + 1}" aria-label="投票选项 {i + 1}">'
            for i, v in enumerate(poll_vals)
        )
        poll_days = str(f.get("poll_days", "3"))
        days_opts = "".join(
            f'<option value="{d}"{" selected" if str(poll_days) == str(d) else ""}>{d} 天</option>' for d in (1, 3, 7)
        )
        sched_val = esc(f.get("scheduled_at", ""))
        sens_checked = ' checked' if str(f.get("sensitive", "")) in ("1", "on", "true") else ''
        body = f'''<header class="x-page-head x-page-head-sub">
  <div class="x-ph-row"><a class="x-ph-back" href="/" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a><h1>发帖</h1><a class="x-ph-action" href="/drafts" title="草稿箱 / 定时发布">{social_ui.icon("clock", 20)}</a></div>
</header>
{err_html}
<form method="post" action="/compose" enctype="multipart/form-data" class="x-compose-page" id="composePageForm">
  <input type="hidden" name="_csrf" value="{csrf}">
  <input type="hidden" name="quote_id" value="{esc(f.get("quote_id", ""))}">
  <input type="hidden" name="next" value="{esc(f.get("next", ""))}">
  <div class="x-cp-row">
    <a class="x-cp-avatar" href="{webui.user_url(self.user["username"])}">{webui.avatar_html(self.user, "lg")}</a>
    <div class="x-cp-main">
      <textarea class="x-cp-text" name="content" id="composeText" rows="7" maxlength="1000" placeholder="此刻在想什么？可以用 #话题# 和 @好友" required>{esc(f.get("content", ""))}</textarea>
      {quote_block}
      <div class="x-cp-upload">
        <label class="x-cp-file">{social_ui.icon("image", 20)}<span>添加图片（自动压缩）</span><input type="file" name="cover" accept="image/*" hidden onchange="this.parentNode.querySelector('span').textContent = this.files[0] ? '已选择：' + this.files[0].name : '添加图片（自动压缩）'"></label>
        <label class="x-cp-file">{social_ui.icon("video", 20)}<span>视频 / GIF（≤35MB）</span><input type="file" name="media" accept=".mp4,.webm,.gif,video/mp4,video/webm,image/gif" hidden onchange="this.parentNode.querySelector('span').textContent = this.files[0] ? '已选择：' + this.files[0].name : '视频 / GIF（≤35MB）'"></label>
        <select name="category_id" class="x-cp-select" aria-label="分类">{"".join(cat_opts)}</select>
      </div>
      <div class="x-cp-extra-grid">
        <div class="x-poll-editor" id="pollEditor">
          <div class="x-cp-extra-title">{social_ui.icon("poll", 17)} 投票 <small>填 2–4 个选项，留空则不开启</small></div>
          <div class="x-poll-inputs" id="pollInputs">{poll_inputs}</div>
          <div class="x-poll-editor-foot">
            <button type="button" class="x-mini-link" id="addPollOption">＋ 添加选项</button>
            <label class="x-inline-field">投票时长 <select name="poll_days" class="x-cp-select sm">{days_opts}</select></label>
          </div>
        </div>
        <div class="x-cp-extra-box">
          <label class="x-cp-extra-label">{social_ui.icon("reply", 17)} 谁可以回复
            <select name="reply_policy" class="x-cp-select">{policy_opts}</select>
          </label>
          <label class="x-cp-extra-label">{social_ui.icon("clock", 17)} 定时发布（可选）
            <input type="datetime-local" name="scheduled_at" class="x-cp-select" value="{sched_val}">
          </label>
        </div>
      </div>
      <label class="x-sens-check"><input type="checkbox" name="sensitive" value="1"{sens_checked}><span>包含敏感内容 <small>不直接展示正文与封面，仅实名认证（站长审核通过）的用户可查看</small></span></label>
      <div class="x-cp-foot">
        <span class="x-cp-tip">短帖最多 1000 字，提交后由本地小模型审核；定时发布填未来时间后点「定时发布」；想写长文请去 <a href="/write">写文章</a>。</span>
        <span class="x-char" data-char-for="composeText">0/1000</span>
      </div>
      <div class="x-cp-actions">
        <a class="x-btn ghost" href="{esc(f.get("next") or "/")}">取消</a>
        {admin_btn}
        <button class="x-btn ghost" type="submit" name="action" value="draft">存草稿</button>
        <button class="x-btn ghost" type="submit" name="action" value="schedule">定时发布</button>
        <button class="x-btn primary" type="submit" name="action" value="submit">发布</button>
      </div>
    </div>
  </div>
</form>'''
        self._html(webui.layout(title="发帖", body=body, user=self.user, query=self.query if status == 200 else None, active="home", rail=False), status)

    def _get_compose(self):
        if not self.user:
            return self._redirect("/login", next="/compose")
        quote_slug = webui.q1(self.query, "quote", "").strip()
        quote = self._post_row(quote_slug) if quote_slug else None
        if quote and quote.get("status") != "published":
            quote = None
        self._render_compose({"quote_id": int(quote["id"]) if quote else ""}, quote=quote)

    def _post_compose(self):
        if not self.user:
            return self._redirect("/login", next="/compose")
        content = self._get("content").strip()
        action = self._get("action", "submit")
        if action not in ("draft", "submit", "publish", "schedule"):
            action = "submit"
        if action == "publish" and self.user.get("role") != "admin":
            action = "submit"
        quote_id_raw = self._get("quote_id").strip()
        quote = None
        if quote_id_raw.isdigit():
            quote = db.one("SELECT id, user_id, slug, title, kind FROM posts WHERE id=%s AND status='published'", (int(quote_id_raw),))
        next_url = self._safe_next(self._get("next"), "")
        sensitive = 1 if self._get("sensitive", "").strip().lower() in ("1", "on", "true", "yes") else 0
        reply_policy = social_extra.normalize_reply_policy(self._get("reply_policy", "everyone"))
        raw_poll = self._getlist("poll_option")
        poll_days_raw = self._get("poll_days", "3").strip()
        poll_days = int(poll_days_raw) if poll_days_raw.isdigit() else 3
        sched_raw = self._get("scheduled_at", "").strip()
        form = {"content": content, "quote_id": quote_id_raw, "category_id": self._get("category_id"), "next": next_url,
                "sensitive": "1" if sensitive else "", "reply_policy": reply_policy, "poll_options": raw_poll,
                "poll_days": poll_days_raw, "scheduled_at": sched_raw}
        quote_row = self._quote_for({"quote_post_id": quote["id"]}) if quote else None
        if len(content) < 2:
            return self._render_compose(form, "至少写 2 个字再发。", 400, quote_row)
        if len(content) > 1000:
            return self._render_compose(form, "短帖最多 1000 个字，长的请发文章。", 400, quote_row)

        poll_json = None
        poll_ends_at = None
        if any(str(x or "").strip() for x in raw_poll):
            try:
                poll_json, poll_ends_at = social_extra.build_poll(raw_poll, poll_days)
            except ValueError as exc:
                return self._render_compose(form, str(exc), 400, quote_row)

        sched_dt = None
        if action == "schedule" or sched_raw:
            sched_dt = social_extra.parse_schedule_input(sched_raw)
            if action == "schedule":
                if not sched_dt:
                    return self._render_compose(form, "请选择定时发布时间。", 400, quote_row)
                now_cmp = datetime.now()
                if sched_dt <= now_cmp + timedelta(seconds=60):
                    return self._render_compose(form, "定时发布时间需要晚于当前时间至少 1 分钟。", 400, quote_row)
                if sched_dt > now_cmp + timedelta(days=45):
                    return self._render_compose(form, "定时发布时间最多支持 45 天内。", 400, quote_row)

        title_src = re.sub(r"#([^#\s<>]{1,20})#?", "", content)
        title_src = re.sub(r"\s+", " ", title_src).strip()
        title = (title_src[:30] or ("引用转发" if quote else "一条新动态")).strip(" ，。,.")
        if len(title) < 2:
            title = "一条新动态"
        excerpt = re.sub(r"\s+", " ", content)[:160]
        category_id = None
        raw_cat = self._get("category_id").strip()
        if raw_cat.isdigit():
            row = db.one("SELECT id FROM categories WHERE id=%s", (int(raw_cat),))
            if row:
                category_id = int(row["id"])

        status, review_status, review_note = "published", "manual_pass", "管理员直接发布"
        if action == "draft":
            status, review_status, review_note = "draft", "none", ""
        elif action == "publish":
            status, review_status, review_note = "published", "manual_pass", "管理员直接发布"
        elif self.user.get("role") == "admin":
            if action == "schedule":
                status, review_status, review_note = "scheduled", "manual_pass", "管理员直接发布 · 定时发布"
            else:
                status, review_status, review_note = "published", "manual_pass", "管理员直接发布"
        else:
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
                status = "pending"
                review_note = (review_note + "（定时发布未生效：需先通过人工复核）").strip()

        saved_cover = None
        saved_media = None
        try:
            cover_files = [f for f in self._file("cover") if f.get("filename") and f.get("data")]
            if cover_files:
                saved_cover = media.save_cover(cover_files[0]["data"], cover_files[0]["filename"])
            media_files = [f for f in self._file("media") if f.get("filename") and f.get("data")]
            if media_files:
                saved_media = media.save_post_media(media_files[0]["data"], media_files[0]["filename"])
        except ValueError as exc:
            if saved_cover:
                media.remove_upload(saved_cover["url"], "covers")
            return self._render_compose(form, str(exc), 400, quote_row)
        except Exception as exc:  # noqa: BLE001
            if saved_cover:
                media.remove_upload(saved_cover["url"], "covers")
            return self._render_compose(form, f"媒体保存失败：{exc}", 400, quote_row)

        now = datetime.now()
        base = webui.slugify_title(title)[:48] or "post"
        slug = f"{base}-{secrets.token_hex(2)}"
        n = 2
        while db.one("SELECT id FROM posts WHERE slug=%s", (slug,)):
            slug = f"{base[:46]}-{n}"
            n += 1
        kind = "quote" if quote else "short"
        published_at = now if status == "published" else None
        try:
            pid = int(db.execute(
                """INSERT INTO posts (user_id, category_id, title, slug, excerpt, content, cover, media_url, media_type,
                                      poll_json, poll_ends_at, reply_policy, scheduled_at, status, review_status,
                                      review_note, is_pinned, allow_comments, kind, quote_post_id, is_sensitive,
                                      created_at, updated_at, published_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,1,%s,%s,%s,NOW(),NOW(),%s)""",
                (self.user["id"], category_id, title[:120], slug, excerpt, content,
                 saved_cover["url"] if saved_cover else "", saved_media["url"] if saved_media else "",
                 saved_media["type"] if saved_media else "", poll_json, poll_ends_at, reply_policy,
                 sched_dt if (action == "schedule" and sched_dt) else None,
                 status, review_status, review_note[:480], kind,
                 int(quote["id"]) if quote else None, sensitive, published_at),
            ))
        except Exception as exc:  # noqa: BLE001
            if saved_cover:
                try:
                    media.remove_upload(saved_cover["url"], "covers")
                except Exception:
                    pass
            if saved_media:
                try:
                    media.remove_upload(saved_media["url"], "media")
                except Exception:
                    pass
            return self._render_compose(form, f"发布失败：{exc}", 500, quote_row)
        tags = ai_writer.extract_hashtags(content)
        if tags:
            self._save_tags_x(pid, tags)
        if saved_cover or saved_media:
            try:
                import moderation_vision
                moderation_vision.enqueue_post(pid)
            except Exception:
                pass
        url = webui.post_url(slug)
        if status == "published":
            if quote and int(quote["user_id"]) != int(self.user["id"]):
                uname = self.user.get("display_name") or self.user["username"]
                self._notify(int(quote["user_id"]), int(self.user["id"]), "quote", f"{uname} 引用转发了你的帖子", url)
            self._notify_mentions(content, int(self.user["id"]), url)
            return self._redirect(next_url or url, msg="发布成功" if action == "publish" else "审核通过，已发布")
        if status == "scheduled":
            return self._redirect(url, msg=f"已设置定时发布：{sched_dt.strftime('%m-%d %H:%M')} 自动公开")
        if status == "pending":
            self._notify_admins(int(self.user["id"]), "audit", f"有一条新帖等待人工复核：《{title}》", "/admin/posts?status=pending")
            try: moderation_flow.schedule_retry_if_needed(int(post["id"]))
            except Exception: pass
            note = "已提交，这条内容被标记为待人工复核，通过后会公开展示"
            if action == "schedule":
                note = "内容被标记为待人工复核，定时未生效；人工通过后会立即公开"
            return self._redirect(url, msg=note)
        return self._redirect(f"/p/{quote(slug, safe='')}/edit", msg="草稿已保存")

    # ============================================================ repost / bookmark
    def _toggle_rel(self, table: str, slug: str, ntype: str, notif_verb: str, field: str) -> None:
        post = self._post_row(slug)
        if not post or post.get("status") != "published":
            if self._wants_json():
                return self._json({"ok": False, "error": "not_found"}, 404)
            return self._not_found("帖子不存在。")
        uid = int(self.user["id"])
        pid = int(post["id"])
        ex = db.one(f"SELECT 1 AS x FROM {table} WHERE user_id=%s AND post_id=%s", (uid, pid))
        if ex:
            db.execute(f"DELETE FROM {table} WHERE user_id=%s AND post_id=%s", (uid, pid))
            active = False
        else:
            db.execute(f"INSERT IGNORE INTO {table} (user_id, post_id) VALUES (%s,%s)", (uid, pid))
            active = True
            if notif_verb and int(post["user_id"]) != uid:
                uname = self.user.get("display_name") or self.user["username"]
                self._notify(int(post["user_id"]), uid, ntype, f"{uname} {notif_verb}你的帖子《{post['title']}》", webui.post_url(slug))
        count = int(db.scalar(f"SELECT COUNT(*) FROM {table} WHERE post_id=%s", (pid,)))
        if self._wants_json():
            return self._json({"ok": True, field: active, "count": count,
                               "message": ("已" + ("转发" if table == "reposts" else "收藏")) if active else ("已取消" + ("转发" if table == "reposts" else "收藏"))})
        self._redirect(self._back_url(webui.post_url(slug)),
                       msg=(("已" + ("转发" if table == "reposts" else "收藏")) if active else ("已取消" + ("转发" if table == "reposts" else "收藏"))))

    def _post_repost(self, slug: str):
        self._toggle_rel("reposts", slug, "repost", "转发", "reposted")

    def _post_bookmark(self, slug: str):
        self._toggle_rel("bookmarks", slug, "", "", "bookmarked")

    # ============================================================ post detail (X style)
    def _can_manage_post_x(self, post: dict) -> bool:
        if not self.user:
            return False
        uid = int(self.user["id"])
        if self.user.get("role") == "admin" or uid == int(post.get("user_id") or 0):
            return True
        if int(post.get("author_is_ai") or 0):
            row = db.one("SELECT owner_id FROM ai_authors WHERE user_id=%s", (post.get("user_id"),))
            if row and int(row.get("owner_id") or 0) == uid:
                return True
        return False

    # ============================================================ sensitive content + realname
    def _render_sensitive_gate(self, post: dict, can_manage: bool):
        uname = post.get("author_username") or "unknown"
        name = post.get("author_name") or uname
        author = {"username": uname, "display_name": name, "avatar": post.get("author_avatar")}
        url = webui.post_url(post["slug"])
        manage = ""
        if can_manage:
            manage = f'<div class="xp-manage-row"><a class="x-mini-link" href="/edit/{int(post["id"])}">编辑帖子</a></div>'
        body = f'''<header class="x-page-head x-page-head-sub">
  <div class="x-ph-row"><a class="x-ph-back" href="{self._back_url('/')}" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a><h1>敏感内容</h1></div>
</header>
<article class="x-post x-post-detail x-sensitive-post">
  <div class="xp-grid">
    <a class="xp-avatar" href="{webui.user_url(uname)}">{webui.avatar_html(author, "lg")}</a>
    <div class="xp-body xp-body-detail">
      <header class="xp-head"><div class="xp-id"><a class="xp-name" href="{webui.user_url(uname)}">{esc(name)}</a><span class="x-badge sensitive">敏感</span><span class="xp-handle-wrap"><a class="xp-handle" href="{webui.user_url(uname)}">@{esc(uname)}</a></span></div></header>
      {social_ui.sensitive_cover(post, self.user, detail=True)}
      {manage}
    </div>
  </div>
</article>'''
        meta = self._page_meta("敏感内容 · 琮盉", "该帖子包含敏感内容，需完成实名认证后由站长审核通过方可查看。", "", url)
        self._html(webui.layout(title="敏感内容", body=body, user=self.user, page=meta, query=self.query, active="post"))

    def _get_realname_page(self):
        if not self.user:
            return self._redirect("/login", next="/settings/realname")
        uid = int(self.user["id"])
        st = realname.status_of(self.user)
        req = realname.latest_request(uid)
        csrf = esc(self.user["_csrf"])
        labels = {"none": "未认证", "pending": "审核中", "approved": "已实名认证", "rejected": "未通过"}
        badge_cls = {"none": "kind", "pending": "pending", "approved": "published", "rejected": "rejected"}.get(st, "kind")
        is_admin_user = self.user.get("role") == "admin"
        if is_admin_user and st != "approved":
            labels[st] = "管理员 · 免实名"
            badge_cls = "published"
        status_card = f'''<section class="x-rn-card">
  <div class="x-rn-head"><b>当前状态</b><span class="x-badge {badge_cls}">{labels.get(st, st)}</span></div>
  <p class="x-rn-desc">敏感内容不会直接显示标题、正文和封面。普通用户需要先向站长提交实名认证申请，站长审核通过后才能查看；管理员不受限制。</p>
  <ul class="x-rn-rules">
    <li>未认证：可以正常浏览普通帖子，敏感内容只显示提示卡。</li>
    <li>审核中：申请已送达站长，通过后会收到站内通知。</li>
    <li>已实名：点开任意敏感帖子，再点「查看内容」即可阅读。</li>
  </ul>
</section>'''
        if st == "approved" and req:
            detail = f'''<section class="x-rn-card">
  <div class="x-rn-head"><b>认证信息</b><span class="x-rn-time">{esc(webui.time_ago(req.get("reviewed_at") or req.get("created_at")))} 通过</span></div>
  <dl class="x-kv"><div><dt>姓名</dt><dd>{esc(req.get("real_name") or self.user.get("realname_name") or "已登记")}</dd></div><div><dt>联系方式</dt><dd>{esc(req.get("contact") or "已登记")}</dd></div>{f'<div><dt>站长备注</dt><dd>{esc(req.get("admin_note") or "—")}</dd></div>' if req.get("admin_note") else ''}</dl>
</section>'''
            body_inner = detail
        elif st == "pending" and req:
            body_inner = f'''<section class="x-rn-card">
  <div class="x-rn-head"><b>申请已提交</b><span class="x-rn-time">{esc(webui.time_ago(req.get("created_at")))}</span></div>
  <dl class="x-kv"><div><dt>姓名</dt><dd>{esc(req.get("real_name") or "")}</dd></div><div><dt>联系方式</dt><dd>{esc(req.get("contact") or "")}</dd></div>{f'<div><dt>申请说明</dt><dd>{esc(req.get("note") or "")}</dd></div>' if req.get("note") else ''}</dl>
  <p class="x-rn-desc">站长还没处理这条申请。审核结果会通过站内通知告诉你，也可以稍后回到这里查看进度。</p>
  <a class="x-btn ghost sm" href="/notifications">去看通知</a>
</section>'''
        elif is_admin_user:
            body_inner = '<section class="x-rn-card"><p class="x-rn-desc">你是站长/管理员，可以查看所有敏感内容，无需提交实名认证。</p></section>'
        else:
            name_val = esc((req or {}).get("real_name") or "")
            contact_val = esc((req or {}).get("contact") or "")
            note_val = esc((req or {}).get("note") or "")
            rejected_html = ""
            if st == "rejected":
                rejected_html = f'''<div class="flash err"><span>!</span><div>上次申请未通过：{esc((req or {}).get("admin_note") or "站长未填写原因")}。可以修改后重新提交。</div></div>'''
            body_inner = f'''{rejected_html}
<form method="post" action="/settings/realname" class="x-form x-rn-form">
  <input type="hidden" name="_csrf" value="{csrf}">
  <label class="x-field"><span>真实姓名</span><input class="x-input" type="text" name="real_name" value="{name_val}" required minlength="2" maxlength="30" placeholder="用于站内人工核对，仅站长可见"></label>
  <label class="x-field"><span>联系方式（手机 / 邮箱 / 微信）</span><input class="x-input" type="text" name="contact" value="{contact_val}" required minlength="5" maxlength="120" placeholder="站长需要能联系到你"></label>
  <label class="x-field"><span>申请说明（可选）</span><textarea class="x-input x-textarea" name="note" rows="3" maxlength="300" placeholder="比如：想看哪类内容、为什么需要认证">{note_val}</textarea></label>
  <p class="x-rn-privacy">提交后仅站长可查看这些信息，用于人工审核；不会公开展示你的姓名与联系方式。</p>
  <div class="x-form-actions"><button class="x-btn primary" type="submit">向站长发送实名认证申请</button></div>
</form>'''
        body = f'''<header class="x-page-head x-page-head-sub">
  <div class="x-ph-row"><a class="x-ph-back" href="/settings/profile" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a><h1>实名认证</h1></div>
</header>
<div class="x-rn-wrap">{status_card}{body_inner}</div>'''
        self._x_render("实名认证", body, active="me", rail=False)

    def _post_realname_page(self):
        if not self.user:
            return self._redirect("/login", next="/settings/realname")
        ok, msg = realname.submit_request(int(self.user["id"]), self._get("real_name"), self._get("contact"), self._get("note"))
        if ok:
            uname = self.user.get("display_name") or self.user["username"]
            self._notify_admins(int(self.user["id"]), "audit", f"{uname} 提交了实名认证申请，等待站长审核", "/admin/realname")
            return self._redirect("/settings/realname", msg=msg)
        return self._redirect("/settings/realname", err=msg)

    def _get_admin_realname(self):
        if not self._admin_guard():
            return
        from routes_ui import _x_head
        from routes_ui_admin import _admin_subnav
        csrf = esc(self.user["_csrf"])
        rows = db.query(
            """SELECT r.*, u.username, u.display_name, u.avatar FROM realname_requests r
               JOIN users u ON u.id=r.user_id
               ORDER BY FIELD(r.status, 'pending', 'approved', 'rejected'), r.id DESC LIMIT 200"""
        )
        pending = [r for r in rows if r.get("status") == "pending"]
        done = [r for r in rows if r.get("status") != "pending"]
        cards = []
        for r in pending:
            av = webui.avatar_html({"username": r["username"], "display_name": r.get("display_name"), "avatar": r.get("avatar")}, "md")
            cards.append(f'''<div class="x-rn-admin-card">
  <div class="x-rn-admin-head"><a href="{webui.user_url(r["username"])}" class="x-rn-user">{av}<span><b>{esc(r.get("display_name") or r["username"])}</b><small>@{esc(r["username"])} · {esc(webui.fmt_dt(r.get("created_at")))}</small></span></a><span class="x-badge pending">审核中</span></div>
  <dl class="x-kv">
    <div><dt>真实姓名</dt><dd>{esc(r.get("real_name") or "")}</dd></div>
    <div><dt>联系方式</dt><dd>{esc(r.get("contact") or "")}</dd></div>
    <div><dt>申请说明</dt><dd>{esc(r.get("note") or "—")}</dd></div>
  </dl>
  <form method="post" action="/admin/realname/{int(r["id"])}/approve" class="x-rn-admin-actions">
    <input type="hidden" name="_csrf" value="{csrf}">
    <input class="x-input" type="text" name="admin_note" maxlength="300" placeholder="给对方的备注（可选，驳回时建议填写原因）">
    <button class="x-btn primary sm" type="submit">通过实名认证</button>
    <button class="x-btn ghost sm" type="submit" formaction="/admin/realname/{int(r["id"])}/reject">驳回</button>
  </form>
</div>''')
        hist = []
        for r in done:
            ok = r.get("status") == "approved"
            hist.append(f'''<div class="x-rn-hist-row">
  <a href="{webui.user_url(r["username"])}"><b>{esc(r.get("display_name") or r["username"])}</b> <small>@{esc(r["username"])}</small></a>
  <span>{esc(r.get("real_name") or "")} · {esc(r.get("contact") or "")}</span>
  <span class="x-badge {'published' if ok else 'rejected'}">{'已通过' if ok else '已驳回'}</span>
  <small>{esc(webui.fmt_dt(r.get("reviewed_at") or r.get("created_at")))}</small>
  {f'<em>{esc(r.get("admin_note") or "")}</em>' if r.get("admin_note") else ''}
</div>''')
        pending_html = "".join(cards) if cards else '<div class="x-empty-small">没有待处理的实名认证申请。</div>'
        hist_html = "".join(hist) if hist else '<div class="x-empty-small">还没有处理记录。</div>'
        body = (
            _x_head("实名认证审核", f"{len(pending)} 条待处理。通过后对方即可查看站内敏感内容；姓名与联系方式仅站长可见。", back="/admin")
            + _admin_subnav("realname")
            + f'<div class="x-rn-admin-pending">{pending_html}</div>'
            + f'<h2 class="x-form-sub">处理记录</h2><div class="x-rn-hist">{hist_html}</div>'
        )
        self._x_render("实名认证审核", body, active="admin", rail=False, main_class="x-admin-page")

    def _post_admin_realname_action(self, rid: int, action: str):
        if not self._admin_guard():
            return
        ok, msg, uid = realname.review_request(rid, action, int(self.user["id"]), self._get("admin_note"))
        if ok and uid:
            if action == "approve":
                self._notify(uid, int(self.user["id"]), "realname", "你的实名认证申请已通过，现在可以查看站内敏感内容了", "/settings/realname")
            else:
                self._notify(uid, int(self.user["id"]), "realname", "你的实名认证申请未通过：" + ((self._get("admin_note") or "").strip()[:80] or "未通过站长审核"), "/settings/realname")
        return self._redirect("/admin/realname", msg=msg if ok else None, err=None if ok else msg)

    def _get_post(self, slug: str):
        post = self._post_row(slug)
        if not post:
            return self._not_found("这篇帖子不存在，或者已经被作者删除。")
        if self.user:
            uid0 = int(self.user["id"])
            if social_extra.is_blocked_between(uid0, int(post.get("user_id") or 0)):
                return self._error(403, "无法查看这条帖子", "你或对方已拉黑另一方，解除拉黑后才能查看。")
        can_manage = self._can_manage_post_x(post)
        is_published = post.get("status") == "published"
        if not is_published and not can_manage:
            return self._not_found("这篇帖子还没有公开发布。")
        sensitive = bool(int(post.get("is_sensitive") or 0))
        verified = realname.is_verified(self.user)
        reveal = (self.query.get("reveal") or [""])[-1] == "1"
        if sensitive and not (can_manage or (verified and reveal)):
            return self._render_sensitive_gate(post, can_manage)
        if is_published:
            db.execute("UPDATE posts SET views=views+1 WHERE id=%s", (post["id"],))
            post["views"] = int(post.get("views") or 0) + 1
            if self.user:
                recommender.mark_pinned_viewed(int(self.user["id"]), int(post.get("id") or 0))
        tags = db.query(
            "SELECT t.* FROM tags t JOIN post_tags pt ON pt.tag_id=t.id WHERE pt.post_id=%s ORDER BY t.id ASC",
            (post["id"],),
        )
        attachments = db.query("SELECT * FROM attachments WHERE post_id=%s ORDER BY id ASC", (post["id"],))
        comments = db.query(
            """SELECT cm.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                      u.role AS author_role, u.is_ai AS author_is_ai
               FROM comments cm JOIN users u ON u.id=cm.user_id
               WHERE cm.post_id=%s AND (cm.status='approved' OR (cm.user_id=%s AND cm.status IN ('pending','rejected')))
               ORDER BY cm.created_at ASC, cm.id ASC""",
            (post["id"], self.user["id"] if self.user else 0),
        )
        comments = social_extra.filter_comments(comments, self.user["id"] if self.user else 0)
        approved_count = sum(1 for c in comments if c.get("status") == "approved")
        post["comments_count"] = approved_count
        post["likes_count"] = int(db.scalar("SELECT COUNT(*) FROM likes WHERE post_id=%s", (post["id"],)))
        post["reposts_count"] = int(db.scalar("SELECT COUNT(*) FROM reposts WHERE post_id=%s", (post["id"],)))
        if self.user:
            uid = int(self.user["id"])
            post["liked"] = bool(db.one("SELECT 1 AS x FROM likes WHERE post_id=%s AND user_id=%s", (post["id"], uid)))
            post["bookmarked"] = bool(db.one("SELECT 1 AS x FROM bookmarks WHERE post_id=%s AND user_id=%s", (post["id"], uid)))
            post["reposted"] = bool(db.one("SELECT 1 AS x FROM reposts WHERE post_id=%s AND user_id=%s", (post["id"], uid)))

        post_link = webui.post_url(post["slug"])
        csrf = esc(self.user["_csrf"]) if self.user else ""
        article_html = ""
        if post.get("kind") == "article":
            content_html = webui.markdown_render(post.get("content") or "")
            try:
                content_html = plugins.apply_filter("content_filter", content_html, post=post, user=self.user)
            except Exception:
                pass
            try:
                footer_plugins = plugins.apply_filter("post_footer", "", post=post, user=self.user)
            except Exception:
                footer_plugins = ""
            status_banner = ""
            if not is_published:
                labels = {"pending": "待人工复核", "draft": "草稿", "rejected": "未通过", "scheduled": "定时发布"}
                st_label = labels.get(post.get("status"), post.get("status"))
                note_txt = ("审核说明：" + esc(post.get("review_note") or "")) if post.get("review_note") else ""
                edit_link = ('<a href="/edit/%d">去编辑 →</a>' % int(post["id"])) if can_manage else ""
                status_banner = '<div class="flash info"><span>i</span><div>预览：当前状态为「%s」，只有作者和管理员可见。%s %s</div></div>' % (esc(st_label), note_txt, edit_link)
            cover_html = f'<figure class="xp-article-cover"><img src="{esc(post["cover"])}" alt="{esc(post["title"])}" loading="lazy"></figure>' if post.get("cover") else ""
            tags_html = ""
            if tags:
                tags_html = '<div class="post-tags">' + "".join(
                    f'<a class="tag" href="{webui.tag_url(t["slug"])}"># {esc(t["name"])}</a>' for t in tags
                ) + "</div>"
            att_html = ""
            if attachments:
                rows = []
                for a in attachments:
                    ext = (a.get("ext") or ".file").lstrip(".").upper()[:5]
                    rows.append(f'''<a class="attachment-row" href="/download/{int(a["id"])}">
  <span class="att-icon">{esc(ext)}</span>
  <span class="att-main"><b>{esc(a["original_name"])}</b><small>{media.human_size(a.get("size", 0))} · 下载 {int(a.get("download_count") or 0)} 次</small></span>
  <span class="att-dl">下载 ↓</span></a>''')
                att_html = f'<section class="attachments"><div class="att-head">附件 <small>{len(attachments)} 个</small></div>{"".join(rows)}</section>'
            article_html = f'''{status_banner}
<h1 class="xp-article-title">{esc(post["title"])}</h1>
{f'<p class="xp-article-lead">{esc(post["excerpt"])}</p>' if post.get("excerpt") else ''}
{cover_html}
<div class="post-content xp-article-content">{content_html}</div>
{att_html}{tags_html}{footer_plugins}'''
        quoted = self._quote_for(post)
        footer_html = ""
        if can_manage:
            edit_href = f"/edit/{int(post['id'])}" if post.get("kind") == "article" else f"/p/{quote(post['slug'], safe='')}/edit"
            footer_html = f'''<div class="xp-manage-row"><a class="x-mini-link" href="{edit_href}">编辑</a>
<form method="post" action="{post_link}/delete" class="inline-form" data-confirm="确定删除这篇帖子吗？删除后不可恢复。"><input type="hidden" name="_csrf" value="{csrf}"><button class="x-mini-link danger" type="submit">删除</button></form></div>'''
        sensitive_unlocked = bool(sensitive and (can_manage or (verified and reveal)))
        card = social_ui.post_card(post, self.user, quoted=quoted, detail=True, footer_html=footer_html, article_html=article_html, sensitive_unlocked=sensitive_unlocked)
        sens_note = ""
        if sensitive and sensitive_unlocked:
            sens_note = '<div class="flash info"><span>!</span><div>这是一条敏感内容帖，你已通过实名认证/管理权限验证，可以查看正文。请勿随意转发扩散。</div></div>' 

        can_reply_here = social_extra.can_reply(post, self.user) if self.user else True
        reply_policy = social_extra.normalize_reply_policy(post.get("reply_policy") or "everyone")
        cm_map = {int(c["id"]): c for c in comments}
        replies = []
        for c in comments:
            cstatus = c.get("status")
            c_badge = ""
            if cstatus == "pending":
                c_badge = '<span class="x-badge pending">待人工复核</span>'
            elif cstatus == "rejected":
                c_badge = '<span class="x-badge rejected">未通过</span>'
            parent_note = ""
            if c.get("parent_id") and int(c["parent_id"]) in cm_map:
                parent = cm_map[int(c["parent_id"])]
                parent_note = f'<span class="x-reply-to">回复 @{esc(parent.get("author_username") or parent.get("author_name"))}</span>'
            reply_btn = ""
            if self.user and is_published and post.get("allow_comments") and can_reply_here:
                reply_btn = f'<button type="button" class="x-reply-act" data-reply-to="{int(c["id"])}" data-reply-name="{esc(c.get("author_name") or c.get("author_username") or "这位朋友")}">回复</button>'
            author = {"username": c["author_username"], "display_name": c.get("author_name"), "avatar": c.get("author_avatar")}
            replies.append(f'''<article class="x-reply{' pending' if cstatus != 'approved' else ''}" id="comment-{int(c["id"])}">
  <a class="x-reply-avatar" href="{webui.user_url(c["author_username"])}">{webui.avatar_html(author, "md")}</a>
  <div class="x-reply-main">
    <div class="x-reply-head"><a href="{webui.user_url(c["author_username"])}"><b>{esc(c.get("author_name") or c["author_username"])}</b></a>{'<span class="x-badge admin">管理员</span>' if c.get("author_role") == "admin" else ''}{'<span class="x-badge ai">AI 作家</span>' if int(c.get("author_is_ai") or 0) else ''}{parent_note}{c_badge}<span class="x-reply-time">{esc(webui.time_ago(c.get("created_at")))}</span></div>
    <div class="x-reply-text">{social_ui.linkify(c.get("content") or "")}</div>
    <div class="x-reply-acts">{reply_btn}</div>
  </div>
</article>''')
        if not replies:
            replies.append('<div class="x-empty-small">还没有回复，来坐第一排。</div>')

        if post.get("allow_comments") and db.setting("allow_comment", "1") == "1":
            if self.user and is_published and not can_reply_here:
                policy_txt = social_extra.REPLY_POLICIES.get(reply_policy, reply_policy)
                reply_form = f'<div class="x-empty-small">作者设置了回复权限：{esc(policy_txt)}，你暂时不能回复这条帖子。</div>'
            elif self.user and is_published:
                reply_form = f'''<form method="post" action="{post_link}/comment" class="x-reply-form" id="commentForm">
  <input type="hidden" name="_csrf" value="{csrf}">
  <input type="hidden" name="parent_id" id="commentParent" value="">
  <div class="x-reply-box-row">
    <a href="{webui.user_url(self.user["username"])}" class="x-reply-avatar">{webui.avatar_html(self.user, "md")}</a>
    <div class="x-reply-box-main">
      <div class="x-reply-hint hidden" id="replyHint">正在回复 <b id="replyName"></b> <button type="button" class="x-mini-link" id="cancelReply">取消</button></div>
      <textarea name="content" id="commentContent" rows="3" maxlength="1000" required placeholder="发布你的回复…"></textarea>
      <div class="x-reply-box-foot"><span>回复也会经过本地模型审核</span><button class="x-btn primary sm" type="submit">回复</button></div>
    </div>
  </div>
</form>'''
            elif is_published:
                reply_form = f'<div class="x-login-strip"><span>登录后参与回复</span><a class="x-btn primary sm" href="/login?next={quote(post_link, safe="")}">登录</a></div>'
            else:
                reply_form = '<div class="x-empty-small">发布后才可以回复。</div>'
        else:
            reply_form = '<div class="x-empty-small">回复已关闭。</div>'

        body = f'''<header class="x-page-head x-page-head-sub">
  <div class="x-ph-row"><a class="x-ph-back" href="{self._back_url('/')}" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a><h1>帖子</h1></div>
</header>
{sens_note}
{card}
<section class="x-replies-sec" id="reply">
  <div class="x-replies-head"><h2>回复 <small>{approved_count}</small></h2></div>
  {reply_form}
  <div class="x-replies">{"".join(replies)}</div>
</section>'''
        meta = self._page_meta(
            f"{post['title']} · {post.get('author_name') or post['author_username']}",
            post.get("excerpt") or webui.excerpt_from_content(post.get("content", "")),
            "", post_link, post.get("cover") or "",
        )
        self._html(webui.layout(title=post["title"], body=body, user=self.user, page=meta, query=self.query, active="post"))

    # ============================================================ profile (X style)
    def _get_profile(self, username: str):
        u = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not u:
            return self._not_found("没有找到这位成员。")
        uid = self._uid()
        is_self = bool(uid and uid == int(u["id"]))
        is_admin = bool(self.user and self.user.get("role") == "admin")
        if u.get("status") != "active" and not (is_self or is_admin):
            return self._not_found("这位成员的主页暂时不可见。")
        can_manage = is_self or is_admin
        is_blocked = bool(self.user and not is_self and social_extra.has_blocked(uid, int(u["id"])))
        blocked_me = bool(self.user and not is_self and db.one("SELECT 1 AS x FROM blocks WHERE blocker_id=%s AND blocked_id=%s", (int(u["id"]), uid)))
        is_muted = bool(self.user and not is_self and social_extra.is_muted(uid, int(u["id"])))
        tab = webui.q1(self.query, "tab", "posts")
        if tab not in ("posts", "replies", "media", "likes"):
            tab = "posts"
        status_clause = "" if can_manage else " AND p.status='published'"
        posts: list[dict] = []
        replies_rows: list[dict] = []
        total_posts = 0
        if tab == "likes":
            posts = db.query(
                POST_SELECT + " JOIN likes lk ON lk.post_id=p.id AND lk.user_id=%s WHERE p.status='published' "
                              "ORDER BY lk.created_at DESC LIMIT 60",
                (uid, uid, uid, int(u["id"])),
            )
        elif tab == "replies":
            replies_rows = db.query(
                """SELECT cm.*, p.slug AS post_slug, p.title AS post_title, p.kind AS post_kind,
                          au.username AS author_username, au.display_name AS author_name, au.avatar AS author_avatar, au.is_ai AS author_is_ai
                   FROM comments cm JOIN posts p ON p.id=cm.post_id JOIN users au ON au.id=p.user_id
                   WHERE cm.user_id=%s AND cm.status='approved' AND p.status='published'
                   ORDER BY cm.created_at DESC, cm.id DESC LIMIT 50""",
                (int(u["id"]),),
            )
        else:
            extra = " AND (p.cover<>'' OR p.media_url<>'')" if tab == "media" else ""
            posts = db.query(
                POST_SELECT + f"WHERE p.user_id=%s{status_clause}{extra} "
                              "ORDER BY p.is_pinned DESC, COALESCE(p.published_at, p.created_at) DESC, p.id DESC LIMIT 80",
                (uid, uid, uid, int(u["id"])),
            )
            total_posts = int(db.scalar("SELECT COUNT(*) FROM posts WHERE user_id=%s AND status='published'", (u["id"],)))
        posts = social_extra.filter_posts(posts, uid) if not can_manage else posts
        followers = int(db.scalar("SELECT COUNT(*) FROM follows WHERE following_id=%s", (u["id"],)))
        following = int(db.scalar("SELECT COUNT(*) FROM follows WHERE follower_id=%s", (u["id"],)))
        likes_received = int(db.scalar("SELECT COUNT(*) FROM likes l JOIN posts p ON p.id=l.post_id WHERE p.user_id=%s AND p.status='published'", (u["id"],)))
        is_following = False
        if self.user and not is_self:
            is_following = bool(db.one("SELECT 1 AS x FROM follows WHERE follower_id=%s AND following_id=%s", (uid, u["id"])))
        ai_row = db.one("SELECT * FROM ai_authors WHERE user_id=%s", (u["id"],)) if int(u.get("is_ai") or 0) else None
        can_edit_ai = bool(ai_row and self.user and (is_admin or int(ai_row.get("owner_id") or 0) == uid))

        if u.get("banner", "").startswith("/uploads/covers/"):
            banner_style = f' style="background-image:url(\'{esc(u["banner"])}\')"'
            banner_cls = "x-banner"
        else:
            hue = int(hashlib.md5(str(u["username"]).encode("utf-8")).hexdigest()[:4], 16) % 360
            banner_style = f' style="--b1:hsl({hue},72%,62%);--b2:hsl({(hue + 48) % 360},68%,52%)"'
            banner_cls = "x-banner x-banner-default"
        if is_self:
            actions = '<a class="x-btn ghost" href="/settings/profile">编辑资料</a><a class="x-btn primary" href="/compose">发帖</a>'
        elif self.user:
            csrf = esc(self.user["_csrf"])
            if blocked_me:
                actions = '<span class="x-profile-relation-note">对方已拉黑你，暂时无法关注或私信</span>'
            else:
                follow_btn = f'''<form method="post" action="{webui.user_url(u["username"])}/follow" class="inline-form" data-follow-form>
  <input type="hidden" name="_csrf" value="{csrf}">
  <button class="x-btn {'ghost' if is_following else 'primary'}" type="submit" data-follow-btn>{'已关注' if is_following else '关注'}</button>
</form>'''
                dm_link = "" if is_blocked else f'<a class="x-btn ghost" href="/messages/{esc(u["username"])}">私信</a>'
                block_btn = f'''<form method="post" action="{webui.user_url(u["username"])}/block" class="inline-form" data-relation-form data-confirm="{'确定解除拉黑吗？' if is_blocked else '确定拉黑对方吗？拉黑后对方无法关注或私信你，你们互相看不到帖子。'}">
  <input type="hidden" name="_csrf" value="{csrf}">
  <button class="x-btn {'danger-ghost' if is_blocked else 'ghost'} sm" type="submit">{'解除拉黑' if is_blocked else '拉黑'}</button>
</form>'''
                mute_btn = "" if is_blocked else f'''<form method="post" action="{webui.user_url(u["username"])}/mute" class="inline-form" data-relation-form>
  <input type="hidden" name="_csrf" value="{csrf}">
  <button class="x-btn {'ghost' if is_muted else 'ghost'} sm" type="submit">{'取消静音' if is_muted else '静音'}</button>
</form>'''
                actions = (follow_btn if not is_blocked else "") + dm_link + block_btn + mute_btn
        else:
            actions = f'<a class="x-btn primary" href="/login?next={quote(webui.user_url(u["username"]), safe="")}">登录后关注</a>'
        badges = ""
        if int(u.get("is_ai") or 0):
            badges += '<span class="x-badge ai">AI 作家</span>'
        if u.get("role") == "admin":
            badges += '<span class="x-badge admin">管理员</span>'
        ai_note = ""
        if u.get("is_ai"):
            if ai_row:
                owner = db.one("SELECT username, display_name FROM users WHERE id=%s", (ai_row.get("owner_id"),)) if ai_row.get("owner_id") else None
                owner_txt = f' · 由 <a href="{webui.user_url(owner["username"])}">@{esc(owner["username"])}</a> 创建' if owner else " · 平台内置"
                ai_note = f'''<div class="x-ai-note"><span>{social_ui.icon("sparkles", 16)} 这位账号由 AI 驱动（{esc(ai_row.get("provider") or "ollama")} · {esc(ai_row.get("model") or "")}）{owner_txt}，内容经审核后发布。</span>{f'<a class="x-mini-link" href="/ai/{int(ai_row["id"])}/edit">管理这位 AI 作家</a>' if can_edit_ai else ''}</div>'''
            else:
                ai_note = '<div class="x-ai-note"><span>这位账号由 AI 驱动。</span></div>'

        tab_posts = " active" if tab == "posts" else ""
        tab_replies = " active" if tab == "replies" else ""
        tab_media = " active" if tab == "media" else ""
        tab_likes = " active" if tab == "likes" else ""
        base_url = webui.user_url(u["username"])
        if tab == "replies":
            if replies_rows:
                rparts = []
                for c in replies_rows:
                    rparts.append(f'''<article class="x-profile-reply">
  <a href="{webui.post_url(c["post_slug"])}#comment-{int(c["id"])}" class="x-pr-context">回复了 @{esc(c.get("author_username") or "")} 的{('文章' if c.get('post_kind') == 'article' else '帖子')}《{esc(c.get("post_title") or "")}》</a>
  <div class="x-profile-reply-main">
    {webui.avatar_html({"username": u["username"], "display_name": u.get("display_name"), "avatar": u.get("avatar")}, "md")}
    <div><div class="x-reply-head"><b>{esc(u.get("display_name") or u["username"])}</b>{badges}<span class="x-reply-time">{esc(webui.time_ago(c.get("created_at")))}</span></div>
    <div class="x-reply-text">{social_ui.linkify(c.get("content") or "")}</div>
    <a class="x-mini-link" href="{webui.post_url(c["post_slug"])}#comment-{int(c["id"])}">查看原帖 →</a></div>
  </div>
</article>''')
                content_html = "".join(rparts)
            else:
                content_html = f'<div class="x-empty"><h3>还没有回复</h3><p>{"去别人的帖子下聊两句吧。" if is_self else "TA 还没有回复过别人。"}</p></div>'
        else:
            if posts:
                content_html = "".join(social_ui.post_card(p, self.user, quoted=self._quote_for(p)) for p in posts)
            else:
                empty_titles = {"likes": ("还没有喜欢的帖子", "点一下爱心，喜欢的帖子会出现在这里。"), "media": ("还没有带图的帖子", "发帖时加一张图片，这里就会亮起来。")}
                h3, desc = empty_titles.get(tab, ("还没有发过帖子", "写下第一条，让主页有点动静。"))
                btn = '<a class="x-btn primary" href="/compose">发第一条</a>' if is_self else ""
                content_html = f'<div class="x-empty"><h3>{h3}</h3><p>{desc}</p>{btn}</div>'

        pending_note = ""
        if can_manage:
            pending = int(db.scalar("SELECT COUNT(*) FROM posts WHERE user_id=%s AND status='pending'", (u["id"],)))
            if pending:
                pending_note = f'<div class="x-note-info">有 {pending} 条内容正在等待人工复核，只有你自己和管理员能看到。</div>'

        if blocked_me or is_blocked:
            content_html = f'<div class="x-empty"><h3>{"对方已拉黑你" if blocked_me else "你已拉黑这位成员"}</h3><p>{"解除拉黑后才能看到 TA 的帖子。" if blocked_me else "TA 的帖子已对你隐藏；可以在上方解除拉黑。"}</p></div>'
        elif is_muted:
            pending_note += '<div class="x-note-info">你已静音这位成员，TA 的帖子不会出现在你的信息流里；主页内容仍可查看。</div>'
        body = f'''<header class="x-page-head x-page-head-sub">
  <div class="x-ph-row"><a class="x-ph-back" href="{self._back_url('/')}" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a><h1>{esc(u.get("display_name") or u["username"])}</h1><span class="x-ph-sub">{int(db.scalar("SELECT COUNT(*) FROM posts WHERE user_id=%s AND status='published'", (u["id"],)))} 条帖子</span></div>
</header>
<div class="x-profile">
  <div class="{banner_cls}"{banner_style} aria-hidden="true"></div>
  <div class="x-profile-top">
    <div class="x-profile-avatar">{webui.avatar_html(u, "xl")}</div>
    <div class="x-profile-actions">{actions}</div>
  </div>
  <div class="x-profile-info">
    <div class="x-profile-name"><h1>{esc(u.get("display_name") or u["username"])}</h1>{badges}</div>
    <div class="x-profile-handle">@{esc(u["username"])}</div>
    <p class="x-profile-bio">{esc(u.get("bio") or "还没有写简介。")}</p>
    <div class="x-profile-meta"><span>加入于 {esc(str(u.get("created_at") or "")[:10])}</span><span>{following} 关注</span><span>{followers} 关注者</span><span>{webui.fmt_num(likes_received)} 获赞</span></div>
  </div>
  {ai_note}
</div>
{pending_note}
<div class="x-tabs x-profile-tabs">
  <a class="x-tab{tab_posts}" href="{base_url}">帖子</a>
  <a class="x-tab{tab_replies}" href="{base_url}?tab=replies">回复</a>
  <a class="x-tab{tab_media}" href="{base_url}?tab=media">媒体</a>
  <a class="x-tab{tab_likes}" href="{base_url}?tab=likes">喜欢</a>
</div>
<div class="x-feed">{content_html}</div>'''
        meta = self._page_meta(f"{u['display_name'] or u['username']} (@{u['username']})", u.get("bio") or "", "", webui.user_url(u["username"]))
        self._html(webui.layout(title=f"{u['display_name'] or u['username']} (@{u['username']})", body=body, user=self.user, page=meta, query=self.query, active="profile"))

    def _post_follow(self, username: str):
        u = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not u:
            return self._not_found("没有找到这位成员。")
        if int(u["id"]) == int(self.user["id"]):
            if self._wants_json():
                return self._json({"ok": False, "error": "不能关注自己"}, 400)
            return self._redirect(webui.user_url(username), err="不能关注自己")
        if social_extra.is_blocked_between(int(self.user["id"]), int(u["id"])):
            if self._wants_json():
                return self._json({"ok": False, "error": "你们之间存在拉黑关系，无法关注"}, 403)
            return self._redirect(webui.user_url(username), err="你们之间存在拉黑关系，无法关注")
        ex = db.one("SELECT 1 AS x FROM follows WHERE follower_id=%s AND following_id=%s", (self.user["id"], u["id"]))
        if ex:
            db.execute("DELETE FROM follows WHERE follower_id=%s AND following_id=%s", (self.user["id"], u["id"]))
            following = False
            msg = f"已取消关注 {u.get('display_name') or username}"
        else:
            db.execute("INSERT IGNORE INTO follows (follower_id, following_id) VALUES (%s,%s)", (self.user["id"], u["id"]))
            following = True
            msg = f"已关注 {u.get('display_name') or username}"
            self._notify(int(u["id"]), int(self.user["id"]), "follow", f"{self.user.get('display_name') or self.user['username']} 关注了你", webui.user_url(self.user["username"]))
        if self._wants_json():
            count = int(db.scalar("SELECT COUNT(*) FROM follows WHERE following_id=%s", (u["id"],)))
            return self._json({"ok": True, "following": following, "followers": count, "message": msg})
        self._redirect(self._back_url(webui.user_url(username)), msg=msg)

    # ============================================================ notifications (X style)
    def _get_notifications(self):
        if not self.user:
            return self._redirect("/login", next="/notifications")
        uid = int(self.user["id"])
        rows = db.query(
            """SELECT n.*, u.username AS actor_username, u.display_name AS actor_name, u.avatar AS actor_avatar, u.is_ai AS actor_is_ai
               FROM notifications n LEFT JOIN users u ON u.id=n.actor_id
               WHERE n.user_id=%s ORDER BY n.created_at DESC, n.id DESC LIMIT 100""",
            (uid,),
        )
        unread = sum(1 for r in rows if not int(r.get("is_read") or 0))
        db.execute("UPDATE notifications SET is_read=1 WHERE user_id=%s AND is_read=0", (uid,))
        icon_map = {"like": "heart", "follow": "user", "comment": "reply", "mention": "message", "repost": "repost",
                    "quote": "repost", "message": "mail", "audit": "admin", "ai": "sparkles", "system": "bell"}
        items = []
        for r in rows:
            ntype = r.get("type") or "system"
            ic = icon_map.get(ntype, "bell")
            actor = {"username": r.get("actor_username"), "display_name": r.get("actor_name"), "avatar": r.get("actor_avatar")}
            av = webui.avatar_html(actor, "md") if r.get("actor_username") else f'<span class="x-note-ic">{social_ui.icon(ic, 20)}</span>'
            href = r.get("url") or "/"
            items.append(
                f'''<a class="x-note{' unread' if not int(r.get('is_read') or 0) else ''}" href="{esc(href)}">
  <span class="x-note-icon type-{esc(ntype)}">{social_ui.icon(ic, 18)}</span>
  <span class="x-note-avatar">{av}</span>
  <span class="x-note-main"><span class="x-note-text">{esc(r.get("text") or "")}</span><span class="x-note-time">{esc(webui.time_ago(r.get("created_at")))}</span></span>
  {'<i class="x-note-dot" title="未读"></i>' if not int(r.get("is_read") or 0) else ''}
</a>'''
            )
        if not items:
            items.append('<div class="x-empty"><h3>还没有通知</h3><p>有人赞你、回复你、关注你或提到你时，会出现在这里。</p></div>')
        body = f'''<header class="x-page-head">
  <div class="x-ph-row"><h1>通知</h1>{f'<span class="x-ph-sub">{unread} 条未读</span>' if unread else ''}</div>
</header>
<div class="x-notes">{"".join(items)}</div>'''
        self._html(webui.layout(title="通知", body=body, user=self.user, query=self.query, active="notifications"))

    # ============================================================ pulse reader (in-site)
    def _pulse_reader_view(self, *, title: str, summary: str, raw_summary: str, url: str, source: str,
                           time_label: str, category_title: str, category_color: str, paragraphs: list[str],
                           fetch_error: str, related: list[dict], heat: str = "", comment: str = "",
                           back_href: str = "/pulse", back_label: str = "今日热点"):
        title = title or "未命名热点"
        brief = summary or raw_summary or ""
        raw_html = ""
        if raw_summary and raw_summary.strip() and raw_summary.strip() != brief.strip():
            raw_html = f'<details class="xr-raw"><summary>查看原始摘要</summary><p>{esc(raw_summary)}</p></details>'
        if paragraphs:
            body_html = '<div class="xr-caption">以下正文抓取自原媒体页面，仅用于站内临时阅读，每日刷新自动清理。</div>' + "".join(
                f"<p>{esc(p)}</p>" for p in paragraphs
            )
        else:
            fallback = raw_summary or brief
            note = f"（{esc(fetch_error)}）" if fetch_error else ""
            body_html = f'''<div class="xr-caption">原站没有开放正文抓取{note}，这里先放摘要；完整内容可以点下方原文。</div>
<p>{esc(fallback)}</p>{f'<p class="xr-extra">{esc(brief)}</p>' if brief and brief.strip() != fallback.strip() else ''}'''
        related_html = ""
        if related:
            rel_rows = "".join(
                f'<a class="xr-rel-item" href="{esc(r["href"])}"><span class="xr-rel-dot" style="background:{esc(r.get("color") or category_color or "#1d9bf0")}"></span><span>{esc(r["title"])}</span></a>'
                for r in related
            )
            related_html = f'<section class="xr-related"><h2>同一频道的其他消息</h2><div class="xr-rel-list">{rel_rows}</div></section>'
        heat_html = f'<span class="xr-heat">{esc(heat)}</span>' if heat else ""
        comment_html = f'<div class="xr-tonight">脉冲点评：{esc(comment)}</div>' if comment else ""
        original_btn = ""
        if url and (url.startswith("http://") or url.startswith("https://")):
            original_btn = f'<a class="x-btn primary" href="{esc(url)}" target="_blank" rel="noopener noreferrer nofollow">去原文看完整报道</a>'
        body = f'''<header class="x-page-head x-page-head-sub">
  <div class="x-ph-row"><a class="x-ph-back" href="{esc(back_href)}" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a><h1>热点阅读</h1><span class="x-ph-sub">{esc(back_label)} · 每日刷新</span></div>
</header>
<article class="x-reader">
  <div class="xr-cat"><span class="xr-dot" style="background:{esc(category_color or "#1d9bf0")}"></span>{esc(category_title or "热点")}</div>
  <h1 class="xr-title">{esc(title)}</h1>
  <div class="xr-meta">{f'<span>{esc(source)}</span>' if source else ''}{f'<span>{esc(time_label)}</span>' if time_label else ''}{heat_html}</div>
  {f'<div class="xr-brief"><div class="xr-brief-label">{social_ui.icon("sparkles", 15)} 脉冲速读</div><p>{esc(brief)}</p>{comment_html}</div>' if brief or comment else ''}
  {raw_html}
  <div class="xr-body">{body_html}</div>
  <div class="xr-source-box">
    <div><b>关于这篇内容</b><span>来自 {esc(source or "原媒体")}。本站只做摘要整理与临时阅读缓存，版权归原作者和原媒体所有；每天的刷新任务会删除旧快照、旧归档与阅读缓存。</span></div>
    {original_btn}
  </div>
  {related_html}
  <div class="xr-back-row"><a class="x-btn ghost" href="{esc(back_href)}">← 返回{esc(back_label)}</a><a class="x-btn ghost" href="/">回琮盉首页</a></div>
</article>'''
        meta = self._page_meta(title, brief[:160], "", f"/pulse/read", url if url.startswith("http") else "")
        self._html(webui.layout(title=f"{title} · 热点阅读", body=body, user=self.user, page=meta, query=self.query, active="pulse-read"))

    def _get_pulse_read(self, article_id: str):
        snap = _read_pulse_snapshot()
        if not snap:
            return self._error(503, "热点还没准备好", "今日热点快照暂时不存在，请稍后再来或先去 /pulse 看看。")
        articles = _all_pulse_articles(snap)
        article = next((a for a in articles if str(a.get("id")) == str(article_id)), None)
        if not article:
            return self._not_found("这条热点已经随着每日刷新被清掉了，去今日热点看看最新的吧。")
        snap_date = str(snap.get("date") or "")
        paragraphs, err = _fetch_fulltext(article.get("url") or "", f"art-{article_id}", snap_date)
        related = []
        for a in articles:
            if a.get("id") != article.get("id") and a.get("_category_key") == article.get("_category_key"):
                related.append({"title": a.get("title") or "", "href": f"/pulse/read/{quote(str(a['id']), safe='')}",
                                "color": a.get("_category_color")})
            if len(related) >= 5:
                break
        self._pulse_reader_view(
            title=article.get("raw_title") or article.get("title") or "",
            summary=article.get("summary") or "",
            raw_summary=article.get("raw_summary") or "",
            url=article.get("url") or "",
            source=article.get("source") or "",
            time_label=article.get("time_label") or "",
            category_title=article.get("_category_title") or "",
            category_color=article.get("_category_color") or "#1d9bf0",
            paragraphs=paragraphs, fetch_error=err, related=related,
            heat=article.get("heat") or "", comment=article.get("ai_comment") or "",
        )

    def _get_pulse_hot(self, list_id: str, rank: int):
        snap = _read_pulse_snapshot()
        if not snap:
            return self._error(503, "热点还没准备好", "今日热点快照暂时不存在，请稍后再来。")
        hl, item, _ = _find_pulse_hot(snap, list_id, int(rank))
        if not hl or not item:
            return self._not_found("这条热榜已经随着每日刷新被清掉了，去今日热点看看最新的吧。")
        snap_date = str(snap.get("date") or "")
        paragraphs, err = _fetch_fulltext(item.get("url") or "", f"hot-{list_id}-{rank}", snap_date)
        related = []
        for idx, it in enumerate(hl.get("items") or []):
            rk = it.get("rank") if it.get("rank") is not None else idx + 1
            if int(rk) != int(rank):
                related.append({"title": it.get("title") or "", "href": f"/pulse/hot/{quote(str(list_id), safe='')}/{int(rk)}",
                                "color": hl.get("color") or "#1d9bf0"})
            if len(related) >= 5:
                break
        self._pulse_reader_view(
            title=item.get("raw_title") or item.get("title") or "",
            summary=item.get("summary") or "",
            raw_summary="",
            url=item.get("url") or "",
            source=f"{hl.get('name') or '热榜'} · 第 {rank} 位",
            time_label=item.get("extra") or "",
            category_title=hl.get("name") or "热榜",
            category_color=hl.get("color") or "#1d9bf0",
            paragraphs=paragraphs, fetch_error=err, related=related,
            heat=item.get("heat") or "", comment=item.get("ai_comment") or "",
            back_href="/pulse", back_label="今日热点",
        )

    def _post_message_request(self, username: str, action: str):
        if not self.user:
            if self._wants_json():
                return self._json({"ok": False, "error": "请先登录"}, 401)
            return self._redirect("/login", next=f"/messages/{quote(username, safe='')}")
        other = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not other:
            return self._not_found("没有找到这位成员。")
        uid, oid = int(self.user["id"]), int(other["id"])
        conv = social_extra.find_conversation(uid, oid)
        if not conv:
            if self._wants_json():
                return self._json({"ok": False, "error": "没有找到这个会话"}, 404)
            return self._redirect("/messages", err="没有找到这个会话")
        if action == "accept":
            ok = social_extra.accept_conversation(int(conv["id"]), uid)
            msg, key, val = "已接受消息请求，可以开始聊天了", "accepted", True
        else:
            ok = social_extra.decline_conversation(int(conv["id"]), uid)
            msg, key, val = "已忽略这条消息请求", "declined", True
        if self._wants_json():
            return self._json({"ok": ok, key: val}, 200 if ok else 403)
        if not ok:
            return self._redirect("/messages", err="操作失败")
        return self._redirect(f"/messages/{quote(username, safe='')}" if action == "accept" else "/messages?tab=requests", msg=msg)

    # ============================================================ v1.5 relation / poll / edit / drafts
    def _post_user_relation(self, username: str, kind: str):
        if not self.user:
            if self._wants_json():
                return self._json({"ok": False, "error": "请先登录"}, 401)
            return self._redirect("/login", next=webui.user_url(username))
        u = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not u:
            return self._not_found("没有找到这位成员。")
        try:
            if kind == "block":
                state = social_extra.toggle_block(int(self.user["id"]), int(u["id"]))
                key, verb_on, verb_off = "blocked", "已拉黑，对方无法关注或私信你", "已解除拉黑"
            else:
                state = social_extra.toggle_mute(int(self.user["id"]), int(u["id"]))
                key, verb_on, verb_off = "muted", "已静音，TA 的帖子不会出现在你的信息流", "已取消静音"
        except ValueError as exc:
            if self._wants_json():
                return self._json({"ok": False, "error": str(exc)}, 400)
            return self._redirect(self._back_url(webui.user_url(username)), err=str(exc))
        if self._wants_json():
            return self._json({"ok": True, key: state, "username": username})
        msg = verb_on if state else verb_off
        back = self._safe_next(self._get("next"), webui.user_url(username))
        return self._redirect(back, msg=msg)

    def _post_muted_word_add(self):
        if not self.user:
            return self._redirect("/login", next="/settings/profile")
        word = self._get("word", "").strip()
        try:
            added = social_extra.add_muted_word(int(self.user["id"]), word)
            if self._wants_json():
                return self._json({"ok": True, "word": added, "words": social_extra.muted_words(int(self.user["id"]))})
            return self._redirect("/settings/profile#privacy", msg=f"已添加屏蔽词「{added}」")
        except ValueError as exc:
            if self._wants_json():
                return self._json({"ok": False, "error": str(exc)}, 400)
            return self._redirect("/settings/profile#privacy", err=str(exc))

    def _post_muted_word_delete(self):
        if not self.user:
            return self._redirect("/login", next="/settings/profile")
        word = self._get("word", "").strip()
        social_extra.remove_muted_word(int(self.user["id"]), word)
        if self._wants_json():
            return self._json({"ok": True, "words": social_extra.muted_words(int(self.user["id"]))})
        return self._redirect("/settings/profile#privacy", msg=f"已移除屏蔽词「{word}」")

    def _post_poll_vote(self, slug: str):
        post = self._post_row(slug)
        if not post or post.get("status") != "published":
            if self._wants_json():
                return self._json({"ok": False, "error": "帖子不存在"}, 404)
            return self._not_found("这篇帖子不存在。")
        if not self.user:
            if self._wants_json():
                return self._json({"ok": False, "error": "请先登录后再投票"}, 401)
            return self._redirect("/login", next=webui.post_url(slug))
        if social_extra.is_blocked_between(int(self.user["id"]), int(post["user_id"])):
            if self._wants_json():
                return self._json({"ok": False, "error": "你们之间存在拉黑关系"}, 403)
            return self._error(403, "无法投票", "你们之间存在拉黑关系。")
        raw = self._get("option_idx", "").strip()
        if not raw.isdigit():
            if self._wants_json():
                return self._json({"ok": False, "error": "请选择一个选项"}, 400)
            return self._redirect(webui.post_url(slug), err="请选择一个选项")
        try:
            data = social_extra.vote_poll(post, int(self.user["id"]), int(raw))
        except ValueError as exc:
            if self._wants_json():
                return self._json({"ok": False, "error": str(exc)}, 400)
            return self._redirect(webui.post_url(slug), err=str(exc))
        if self._wants_json():
            return self._json({"ok": True, "poll": data})
        return self._redirect(self._back_url(webui.post_url(slug)), msg="投票成功，可随时改投")

    def _render_post_edit(self, post: dict, form: dict | None = None, err: str = "", status: int = 200):
        f = dict(form or {})
        content = f.get("content", post.get("content") or "")
        reply_policy = social_extra.normalize_reply_policy(f.get("reply_policy", post.get("reply_policy") or "everyone"))
        sensitive = str(f.get("sensitive", "1" if int(post.get("is_sensitive") or 0) else "")) in ("1", "on", "true")
        csrf = esc(self.user["_csrf"])
        policy_opts = "".join(
            f'<option value="{k}"{" selected" if reply_policy == k else ""}>{esc(v)}</option>' for k, v in social_extra.REPLY_POLICIES.items()
        )
        err_html = f'<div class="flash err"><span>!</span><div>{esc(err)}</div></div>' if err else ""
        media_preview = social_ui.post_media_html(post)
        poll_note = ""
        if post.get("poll_json"):
            poll_note = '<div class="x-note-info">这条帖子带有投票，投票创建后不可修改。</div>'
        body = f'''<header class="x-page-head x-page-head-sub">
  <div class="x-ph-row"><a class="x-ph-back" href="{webui.post_url(post["slug"])}" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a><h1>编辑帖子</h1></div>
</header>
{err_html}
<form method="post" action="/p/{quote(post["slug"], safe="")}/edit" enctype="multipart/form-data" class="x-compose-page">
  <input type="hidden" name="_csrf" value="{csrf}">
  <div class="x-cp-main">
    <textarea class="x-cp-text" name="content" id="postEditText" rows="7" maxlength="1000" required>{esc(content)}</textarea>
    {media_preview}
    {poll_note}
    <div class="x-cp-upload">
      <label class="x-cp-file">{social_ui.icon("image", 20)}<span>更换封面图（可选）</span><input type="file" name="cover" accept="image/*" hidden></label>
      <label class="x-cp-file">{social_ui.icon("video", 20)}<span>更换视频 / GIF（可选）</span><input type="file" name="media" accept=".mp4,.webm,.gif,video/mp4,video/webm,image/gif" hidden></label>
      <label class="x-cp-extra-label">{social_ui.icon("reply", 17)} 谁可以回复
        <select name="reply_policy" class="x-cp-select">{policy_opts}</select>
      </label>
    </div>
    <label class="x-sens-check"><input type="checkbox" name="sensitive" value="1"{' checked' if sensitive else ''}><span>包含敏感内容</span></label>
    <div class="x-cp-foot"><span class="x-cp-tip">修改后会重新审核（管理员直接保存），并显示「已编辑」标记。</span><span class="x-char" data-char-for="postEditText">{len(content)}/1000</span></div>
    <div class="x-cp-actions">
      <a class="x-btn ghost" href="{webui.post_url(post["slug"])}">取消</a>
      <button class="x-btn ghost" type="submit" name="action" value="draft">存为草稿</button>
      <button class="x-btn primary" type="submit" name="action" value="submit">保存修改</button>
    </div>
  </div>
</form>'''
        self._html(webui.layout(title="编辑帖子", body=body, user=self.user, query=self.query, active="home", rail=False), status)

    def _get_post_edit(self, slug: str):
        if not self.user:
            return self._redirect("/login", next=f"/p/{quote(slug, safe='')}/edit")
        post = self._post_row(slug)
        if not post:
            return self._not_found("这篇帖子不存在。")
        if not self._can_manage_post_x(post):
            return self._error(403, "没有权限编辑", "只能编辑自己的帖子。")
        if post.get("kind") == "article":
            return self._redirect(f"/edit/{int(post['id'])}")
        self._render_post_edit(post)

    def _post_post_edit(self, slug: str):
        if not self.user:
            return self._redirect("/login", next=f"/p/{quote(slug, safe='')}/edit")
        post = self._post_row(slug)
        if not post:
            return self._not_found("这篇帖子不存在。")
        if not self._can_manage_post_x(post):
            return self._error(403, "没有权限编辑", "只能编辑自己的帖子。")
        if post.get("kind") == "article":
            return self._redirect(f"/edit/{int(post['id'])}")
        content = self._get("content").strip()
        reply_policy = social_extra.normalize_reply_policy(self._get("reply_policy", post.get("reply_policy") or "everyone"))
        sensitive = 1 if self._get("sensitive", "").strip().lower() in ("1", "on", "true", "yes") else 0
        action = self._get("action", "submit")
        form = {"content": content, "reply_policy": reply_policy, "sensitive": "1" if sensitive else ""}
        if len(content) < 2:
            return self._render_post_edit(post, form, "至少写 2 个字。", 400)
        if len(content) > 1000:
            return self._render_post_edit(post, form, "短帖最多 1000 个字。", 400)
        old_status = post.get("status") or "published"
        is_admin = self.user.get("role") == "admin" or (int(post.get("author_is_ai") or 0) and self.user.get("role") == "admin")
        status, review_status, review_note = old_status, post.get("review_status") or "manual_pass", post.get("review_note") or ""
        if action == "draft":
            status, review_status, review_note = "draft", "none", ""
        elif old_status == "draft" and action != "draft":
            # 草稿提交发布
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
            return self._render_post_edit(post, form, str(exc), 400)
        except Exception as exc:  # noqa: BLE001
            if new_cover:
                media.remove_upload(new_cover["url"], "covers")
            return self._render_post_edit(post, form, f"媒体保存失败：{exc}", 400)

        title_src = re.sub(r"#([^#\s<>]{1,20})#?", "", content)
        title = re.sub(r"\s+", " ", title_src).strip()[:30] or (post.get("title") or "一条动态")
        excerpt = re.sub(r"\s+", " ", content)[:160]
        cover_url = new_cover["url"] if new_cover else (post.get("cover") or "")
        media_url = new_media["url"] if new_media else (post.get("media_url") or "")
        media_type = new_media["type"] if new_media else (post.get("media_type") or "")
        edited_at_expr = "NOW()"
        published_at = post.get("published_at")
        if status == "published" and not published_at:
            published_at = datetime.now()
        db.execute(
            """UPDATE posts SET title=%s, excerpt=%s, content=%s, cover=%s, media_url=%s, media_type=%s,
                               reply_policy=%s, is_sensitive=%s, status=%s, review_status=%s, review_note=%s,
                               edited_at=NOW(), edit_count=edit_count+1, updated_at=NOW(), published_at=%s
               WHERE id=%s""",
            (title[:120], excerpt, content, cover_url, media_url, media_type, reply_policy, sensitive,
             status, review_status, str(review_note or "")[:480], published_at, int(post["id"])),
        )
        if new_cover and post.get("cover") and post.get("cover") != cover_url:
            try:
                media.remove_upload(post["cover"], "covers")
            except Exception:
                pass
        if new_media and post.get("media_url") and post.get("media_url") != media_url:
            try:
                media.remove_upload(post["media_url"], "media")
            except Exception:
                pass
        if new_cover or new_media:
            try:
                import moderation_vision
                moderation_vision.reset_and_enqueue(int(post["id"]))
            except Exception:
                pass
        elif cover_url or media_url:
            try:
                import moderation_vision
                moderation_vision.enqueue_post(int(post["id"]))
            except Exception:
                pass
        tags = ai_writer.extract_hashtags(content)
        self._save_tags_x(int(post["id"]), tags)
        url = webui.post_url(slug)
        if status == "pending":
            if not is_admin:
                self._notify_admins(int(self.user["id"]), "audit", f"有一条编辑后的帖子等待人工复核：《{title}》", "/admin/posts?status=pending")
            try: moderation_flow.schedule_retry_if_needed(int(post["id"]))
            except Exception: pass
            return self._redirect(url, msg="修改已保存，正在等待人工复核")
        if status == "draft":
            return self._redirect(f"/p/{quote(slug, safe='')}/edit", msg="已存为草稿")
        return self._redirect(url, msg="修改已保存" + ("，已重新公开" if old_status in ("draft", "pending") and status == "published" else ""))

    def _get_drafts(self):
        if not self.user:
            return self._redirect("/login", next="/drafts")
        uid = int(self.user["id"])
        rows = db.query(
            POST_SELECT + "WHERE p.user_id=%s AND p.status IN ('draft','pending','scheduled') "
                          "ORDER BY COALESCE(p.scheduled_at, p.updated_at) DESC LIMIT 100",
            (uid, uid, uid, uid),
        )
        items = []
        for p in rows:
            st = p.get("status") or "draft"
            st_label = {"draft": "草稿", "pending": "待人工复核", "scheduled": "定时发布"}.get(st, st)
            badge_cls = "ai-tag" if st == "draft" else ("ai-tag warn" if st == "pending" else "ai-tag ok")
            when = ""
            if st == "scheduled" and p.get("scheduled_at"):
                when = f'<span>定于 {esc(webui.fmt_dt(p.get("scheduled_at")))} 自动发布</span>'
            edit_href = f"/p/{quote(p['slug'], safe='')}/edit" if p.get("kind") != "article" else f"/edit/{int(p['id'])}"
            view_href = webui.post_url(p["slug"])
            text = webui.excerpt_from_content(p.get("content") or "", 120) if p.get("kind") == "article" else (p.get("content") or "").replace("\n", " ")[:120]
            items.append(f'''<article class="x-draft-item">
  <div class="x-draft-head"><span class="{badge_cls}">{esc(st_label)}</span>{when}<span class="x-draft-time">更新于 {esc(webui.time_ago(p.get("updated_at") or p.get("created_at")))}</span></div>
  <a class="x-draft-title" href="{edit_href}">{esc(p.get("title") or "未命名")}</a>
  <p class="x-draft-text">{esc(text)}</p>
  <div class="x-draft-acts"><a class="x-btn ghost sm" href="{edit_href}">继续编辑</a><a class="x-mini-link" href="{view_href}">预览</a>
  <form method="post" action="{view_href}/delete" class="inline-form" data-confirm="确定删除这条内容吗？"><input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}"><button class="x-mini-link danger" type="submit">删除</button></form></div>
</article>''')
        content_html = "".join(items) or '''<div class="x-empty"><h3>草稿箱是空的</h3><p>发帖时点「存草稿」或「定时发布」，内容会出现在这里。</p><a class="x-btn primary" href="/compose">去发帖</a></div>'''
        body = f'''<header class="x-page-head x-page-head-sub">
  <div class="x-ph-row"><a class="x-ph-back" href="/compose" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a><h1>草稿箱</h1><span class="x-ph-action-group"><a class="x-btn primary sm" href="/compose">＋ 新帖</a></span></div>
  <p class="x-page-desc">这里存放你的草稿、待复核内容和定时发布内容。</p>
</header>
<div class="x-drafts">{content_html}</div>'''
        self._html(webui.layout(title="草稿箱", body=body, user=self.user, query=self.query, active="home"))

    # ============================================================ AI writers workshop
    def _ai_can_manage(self, author: dict) -> bool:
        if not self.user:
            return False
        return bool(self.user.get("role") == "admin" or int(author.get("owner_id") or 0) == int(self.user["id"]))

    def _get_ai_chat(self):
        if not self.user:
            return self._redirect("/login", next="/ai/chat")
        _ai_maybe_launch()
        authors = db.query(
            """SELECT a.id, a.name, a.persona, a.model, a.provider, a.enabled, a.is_builtin, a.owner_id,
                      u.username, u.display_name, u.avatar, u.bio
               FROM ai_authors a JOIN users u ON u.id=a.user_id
               ORDER BY a.is_builtin DESC, a.id ASC"""
        )
        chips = []
        for i, a in enumerate(authors):
            on = " active" if i == 0 else ""
            nm = a.get("display_name") or a.get("name") or a.get("username") or "AI"
            avatar = webui.avatar_html({"username": a.get("username"), "display_name": nm, "avatar": a.get("avatar")}, "xs")
            chips.append(
                f'<button type="button" class="x-ai-chip{on}" data-id="{int(a["id"])}" data-name="{esc(nm)}" '
                f'data-username="{esc(a.get("username") or "")}" data-avatar="{esc(a.get("avatar") or "")}">'
                f'{avatar}<span>{esc(nm)}</span></button>'
            )
        first_name = esc((authors[0].get("display_name") or authors[0].get("name") or "AI") if authors else "AI")
        first_id = int(authors[0]["id"]) if authors else 0
        back_icon = social_ui.icon("arrow_left", 20)
        send_icon = social_ui.icon("send", 17)
        chips_html = "".join(chips) or '<span class="x-muted small">还没有 AI 作家，请先让管理员创建一位。</span>'
        header = f"""<header class="x-page-head x-ai-head">
  <div class="x-ph-row"><a class="x-ph-back" href="/ai" aria-label="返回 AI 作家">{back_icon}</a><h1>和 AI 作家聊聊写什么</h1><span class="x-ph-action-group"><a class="x-mini-link" href="/ai">作家列表</a></span></div>
  <p class="x-page-desc">直接告诉 TA 这次想写什么。TA 会翻站内帖子找素材，给出草稿；满意就点发布，不满意就继续说，比如“再口语一点”。</p>
  <div class="x-ai-authors" id="aiAuthors" role="tablist" aria-label="选择 AI 作家">{chips_html}</div>
</header>"""
        welcome = f"""<div class="x-ai-welcome" id="aiWelcome">
  <div class="x-ai-welcome-mark">{social_ui.icon("sparkles", 22)}</div>
  <b>想写点什么？</b>
  <p>说说主题、角度或你刚看到的素材。也可以从下面挑一个开头：</p>
  <div class="x-ai-suggest">
    <button type="button" class="x-ai-sg">写一条关于今天天气的观察</button>
    <button type="button" class="x-ai-sg">聊聊折腾 NAS 和 IPv6 的真实感受</button>
    <button type="button" class="x-ai-sg">写点日常消费里的小发现</button>
    <button type="button" class="x-ai-sg">来一篇周末随笔</button>
  </div>
</div>"""
        body = f"""<div class="x-ai-chat-shell">
  {header}
  <div class="x-ai-log" id="aiLog" data-author-id="{first_id}" data-author-name="{first_name}">{welcome}</div>
  <form class="x-chat-form x-ai-form" id="aiChatForm" autocomplete="off">
    <textarea id="aiInput" rows="1" maxlength="500" placeholder="想写点什么？比如：写一条关于今天降温的观察…" aria-label="告诉 AI 作家这次要写什么"></textarea>
    <button class="x-chat-send" type="submit" id="aiSend">{send_icon}<span>发送</span></button>
  </form>
</div>"""
        script = r"""<script>
(function () {
  var log = document.getElementById('aiLog');
  var form = document.getElementById('aiChatForm');
  var input = document.getElementById('aiInput');
  var sendBtn = document.getElementById('aiSend');
  var chips = document.querySelectorAll('.x-ai-chip');
  var meta = document.querySelector('meta[name="csrf-token"]');
  var CSRF = meta ? meta.getAttribute('content') || '' : '';
  var authorId = Number(log.getAttribute('data-author-id') || 0);
  var authorName = log.getAttribute('data-author-name') || 'AI';
  var authorUser = '';
  var history = [];
  var busy = false;
  var welcomeHtml = log.innerHTML;

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]; }); }
  function scrollBottom() { log.scrollTop = log.scrollHeight; }
  function avatarHtml() {
    return '<span class="x-ai-avatar"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/></svg></span>';
  }
  function addRow(role, html) {
    var row = document.createElement('div');
    row.className = 'x-ai-row ' + role;
    if (role === 'ai') row.innerHTML = avatarHtml() + '<div class="x-ai-bubble-wrap"><div class="x-ai-who">' + esc(authorName) + ' <small>@' + esc(authorUser) + '</small></div>' + html + '</div>';
    else row.innerHTML = '<div class="x-ai-bubble-wrap">' + html + '</div>';
    log.appendChild(row);
    scrollBottom();
    return row;
  }
  function bubble(text) { return '<div class="x-chat-bubble x-ai-bubble"><div class="x-chat-text">' + esc(text).replace(/\n/g, '<br>') + '</div></div>'; }
  function addSources(sources) {
    if (!sources || !sources.length) return;
    var box = document.createElement('div');
    box.className = 'x-ai-src';
    box.innerHTML = '<span>翻到的站内参考：</span>' + sources.map(function (s) {
      return '<a href="/post/' + encodeURIComponent(s.slug || '') + '" target="_blank" rel="noopener">《' + esc(s.title || '') + '》</a>';
    }).join('');
    log.appendChild(box);
    scrollBottom();
  }
  function addDraft(draft, canManage) {
    var card = document.createElement('div');
    card.className = 'x-ai-draft';
    card.innerHTML =
      '<div class="x-ai-draft-head"><b>草稿</b><span class="x-ai-draft-tip">' + (canManage ? '可以改一改再发布' : '只有管理员或作家的创建者可以代发，你可以复制正文') + '</span></div>' +
      '<input class="x-ai-draft-title" maxlength="80" value="' + esc(draft.title || '') + '" aria-label="草稿标题">' +
      '<textarea class="x-ai-draft-body" rows="10" maxlength="4000" aria-label="草稿正文">' + esc(draft.content || '') + '</textarea>' +
      '<div class="x-ai-draft-foot"><span class="x-ai-cc">0 / 4000</span>' +
      '<button type="button" class="x-btn ghost sm x-ai-copy">复制正文</button>' +
      (canManage ? '<button type="button" class="x-btn primary sm x-ai-pub">用 ' + esc(authorName) + ' 发布</button>' : '') +
      '</div>';
    log.appendChild(card);
    var bodyEl = card.querySelector('.x-ai-draft-body');
    var cc = card.querySelector('.x-ai-cc');
    function upd() { cc.textContent = bodyEl.value.length + ' / 4000'; }
    bodyEl.addEventListener('input', upd); upd();
    card.querySelector('.x-ai-copy').addEventListener('click', function () {
      var txt = (card.querySelector('.x-ai-draft-title').value + '\n\n' + bodyEl.value).trim();
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(txt).then(function () { window.congheToast && window.congheToast('已复制草稿'); });
      else { bodyEl.select(); document.execCommand('copy'); window.congheToast && window.congheToast('已复制到剪贴板'); }
    });
    var pub = card.querySelector('.x-ai-pub');
    if (pub) pub.addEventListener('click', function () {
      var title = card.querySelector('.x-ai-draft-title').value.trim();
      var content = bodyEl.value.trim();
      if (content.length < 20) { window.congheToast && window.congheToast('正文太短了，至少 20 个字'); return; }
      pub.disabled = true; pub.textContent = '发布中…';
      fetch('/api/v1/ai/chat/publish', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRF-Token': CSRF },
        body: JSON.stringify({ author_id: authorId, title: title, content: content })
      }).then(function (r) { return r.json(); }).then(function (d) {
        if (!d.ok) throw new Error(d.message || d.error || '发布失败');
        pub.textContent = d.status === 'published' ? '已发布' : '已提交审核';
        pub.disabled = true;
        card.querySelector('.x-ai-draft-title').disabled = true; bodyEl.disabled = true;
        var a = document.createElement('a');
        a.className = 'x-mini-link x-ai-pub-link'; a.href = d.url || '#'; a.textContent = d.status === 'published' ? '去看帖子 →' : '等待人工复核 →';
        card.querySelector('.x-ai-draft-foot').appendChild(a);
        window.congheToast && window.congheToast(d.status === 'published' ? '已发布，去首页看看' : '已提交人工复核');
      }).catch(function (err) {
        pub.disabled = false; pub.textContent = '用 ' + authorName + ' 发布';
        window.congheToast && window.congheToast(err.message || '发布失败');
      });
    });
    scrollBottom();
  }
  function resetChat() {
    history = []; log.innerHTML = welcomeHtml; bindSuggestions(); scrollBottom();
  }
  function bindSuggestions() {
    Array.prototype.forEach.call(log.querySelectorAll('.x-ai-sg'), function (b) {
      b.addEventListener('click', function () { input.value = b.textContent; autoGrow(); input.focus(); });
    });
  }
  function autoGrow() { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 120) + 'px'; }
  input.addEventListener('input', autoGrow);
  input.addEventListener('keydown', function (e) { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  bindSuggestions();
  try {
    var savedAuthor = localStorage.getItem('conghe_ai_author');
    if (savedAuthor) {
      Array.prototype.forEach.call(chips, function (chip) {
        if (chip.getAttribute('data-id') === savedAuthor) {
          Array.prototype.forEach.call(chips, function (c) { c.classList.remove('active'); });
          chip.classList.add('active');
          authorId = Number(chip.getAttribute('data-id') || 0);
          authorName = chip.getAttribute('data-name') || 'AI';
          authorUser = chip.getAttribute('data-username') || '';
        }
      });
    }
  } catch (e) {}
  Array.prototype.forEach.call(chips, function (chip) {
    chip.addEventListener('click', function () {
      if (busy) return;
      Array.prototype.forEach.call(chips, function (c) { c.classList.remove('active'); });
      chip.classList.add('active');
      authorId = Number(chip.getAttribute('data-id') || 0);
      authorName = chip.getAttribute('data-name') || 'AI';
      authorUser = chip.getAttribute('data-username') || '';
      try { localStorage.setItem('conghe_ai_author', String(authorId)); } catch (e) {}
      resetChat();
    });
  });
  if (chips.length) authorUser = chips[0].getAttribute('data-username') || '';
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    if (busy) return;
    var msg = input.value.trim();
    if (!msg) { input.focus(); return; }
    busy = true; sendBtn.disabled = true; sendBtn.querySelector('span').textContent = '思考中';
    var w = log.querySelector('#aiWelcome'); if (w) w.remove();
    addRow('mine', bubble(msg));
    input.value = ''; autoGrow();
    var typing = addRow('ai', '<div class="x-chat-bubble x-ai-bubble x-ai-typing"><span></span><span></span><span></span></div>');
    var prevHistory = history.slice(-8);
    history.push({ role: 'user', content: msg });
    fetch('/api/v1/ai/chat', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRF-Token': CSRF },
      body: JSON.stringify({ message: msg, author_id: authorId, history: prevHistory })
    }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (res) {
        typing.remove();
        if (!res.ok || !res.d.ok) throw new Error((res.d && (res.d.message || res.d.error)) || 'AI 作家开小差了');
        var d = res.d;
        if (d.author) { authorName = d.author.name || authorName; authorUser = d.author.username || authorUser; }
        addRow('ai', bubble(d.reply || '我在，想写点什么？'));
        addSources(d.sources || []);
        if (d.draft) {
          addDraft(d.draft, !!d.can_manage);
          history.push({ role: 'assistant', content: (d.reply || '') + '\n[上一版草稿]\n标题：' + d.draft.title + '\n正文：' + d.draft.content });
        } else {
          history.push({ role: 'assistant', content: d.reply || '' });
        }
      }).catch(function (err) {
        typing.remove();
        addRow('ai', '<div class="x-ai-err">' + esc(err.message || '请求失败，请稍后再试') + '</div>');
      }).finally(function () {
        busy = false; sendBtn.disabled = false; sendBtn.querySelector('span').textContent = '发送'; input.focus();
      });
  });
})();
</script>"""
        html = webui.layout(
            title="和 AI 作家聊聊写什么",
            body=body + script,
            user=self.user,
            query=self.query,
            active="ai-chat",
            main_class="x-chat-page x-ai-chat",
            hide_rail=True,
        )
        self._html(html)

    def _get_ai(self):
        _ai_maybe_launch()
        uid = self._uid()
        csrf = esc((self.user or {}).get("_csrf", ""))
        authors = db.query(
            """SELECT a.*, u.username, u.display_name, u.avatar, u.bio, u.status AS user_status,
                      (SELECT COUNT(*) FROM follows f WHERE f.following_id=u.id) AS followers_count,
                      EXISTS(SELECT 1 FROM follows f WHERE f.follower_id=%s AND f.following_id=u.id) AS is_following
               FROM ai_authors a JOIN users u ON u.id=a.user_id
               ORDER BY a.is_builtin DESC, a.id ASC""",
            (uid,),
        )
        cards = []
        for a in authors:
            can_manage = self._ai_can_manage(a)
            can_edit = can_manage
            au = {"username": a["username"], "display_name": a.get("display_name"), "avatar": a.get("avatar")}
            recent_where = "p.user_id=%s" + ("" if can_manage else " AND p.status='published'")
            recent = db.query(
                f"SELECT p.id,p.title,p.slug,p.status,p.kind,p.published_at,p.created_at FROM posts p WHERE {recent_where} ORDER BY p.id DESC LIMIT 3",
                (int(a["user_id"]),),
            )
            rec_rows = []
            for p in recent:
                if p.get("status") == "published":
                    href = webui.post_url(p["slug"])
                    badge = ""
                else:
                    href = f"/edit/{int(p['id'])}"
                    badge = f' <em class="ai-post-state">{esc({"pending": "待复核", "draft": "草稿"}.get(p.get("status"), p.get("status")))}</em>'
                rec_rows.append(f'<a class="ai-recent-item" href="{href}"><span>{esc(p.get("title") or "")}</span>{badge}</a>')
            recent_html = '<div class="ai-recent">' + ("".join(rec_rows) if rec_rows else '<span class="ai-recent-empty">还没有生成过帖子</span>') + "</div>"
            if self.user and not can_manage:
                follows = bool(a.get("is_following"))
                follow_html = f'''<form method="post" action="{webui.user_url(a["username"])}/follow" class="inline-form" data-follow-form>
  <input type="hidden" name="_csrf" value="{csrf}">
  <button class="x-follow-mini{' following' if follows else ''}" type="submit" data-follow-btn>{'已关注' if follows else '关注'}</button>
</form>'''
            elif not self.user:
                follow_html = f'<a class="x-follow-mini" href="/login?next=/ai">关注</a>'
            else:
                follow_html = ""
            manage_html = ""
            if can_edit:
                topic_input = f'<input type="text" name="topic" maxlength="60" placeholder="指定话题（可留空，让它自己找）" aria-label="生成话题">' if True else ""
                manage_html = f'''<div class="ai-manage">
  <form method="post" action="/ai/{int(a["id"])}/generate" class="ai-generate-form">
    <input type="hidden" name="_csrf" value="{csrf}">
    {topic_input}
    <button class="x-btn primary sm" type="submit" {'disabled' if not int(a.get("enabled") or 0) else ''}>{social_ui.icon("sparkles", 15)} 生成一条</button>
  </form>
  <form method="post" action="/ai/{int(a["id"])}/video" class="ai-generate-form">
    <input type="hidden" name="_csrf" value="{csrf}">
    {topic_input}
    <button class="x-btn ghost sm" type="submit" {'disabled' if (not int(a.get("enabled") or 0) or not int(a.get("video_enabled") or 0)) else ''}>{social_ui.icon("video", 15)} 生成短视频</button>
  </form>
  <div class="ai-manage-links">
    <a class="x-btn ghost sm" href="/ai/{int(a["id"])}/edit">编辑配置</a>
    {'<form method="post" action="/ai/%d/delete" class="inline-form" data-confirm="确定删除这位 AI 作家吗？已发布的帖子会保留。"><input type="hidden" name="_csrf" value="%s"><button class="x-btn danger-ghost sm" type="submit">删除</button></form>' % (int(a["id"]), csrf) if not int(a.get("is_builtin") or 0) else ''}
  </div>
</div>'''
            last_err = f'<div class="ai-error">上次生成失败：{esc(a.get("last_error") or "")}</div>' if a.get("last_error") else ""
            enabled_badge = '<span class="ai-tag ok">启用中</span>' if int(a.get("enabled") or 0) else '<span class="ai-tag off">已停用</span>'
            auto_badge = '<span class="ai-tag">审核通过自动发布</span>' if int(a.get("auto_publish") or 0) else '<span class="ai-tag">只生成草稿</span>'
            video_badge = (f'<span class="ai-tag video">可发短视频 · 约每 {int(a.get("video_every") or 3)} 条 1 条</span>' if int(a.get("video_enabled") or 0) else '<span class="ai-tag off">短视频关</span>')
            builtin_badge = '<span class="ai-tag brand">平台内置</span>' if int(a.get("is_builtin") or 0) else '<span class="ai-tag">用户自建</span>'
            next_run = webui.fmt_dt(a.get("next_run_at")) if a.get("next_run_at") else "—"
            last_run = webui.fmt_dt(a.get("last_run_at")) if a.get("last_run_at") else "还没生成过"
            cards.append(f'''<article class="ai-card">
  <div class="ai-card-head">
    <a class="ai-card-who" href="{webui.user_url(a["username"])}">{webui.avatar_html(au, "lg")}
      <span class="ai-card-names"><b>{esc(a.get("display_name") or a.get("name") or a["username"])}</b><em class="ai-dot">AI</em><small>@{esc(a["username"])}</small></span>
    </a>
    <div class="ai-card-side">{follow_html}</div>
  </div>
  <p class="ai-persona">{esc((a.get("bio") or a.get("persona") or "")[:220])}</p>
  <div class="ai-tags">{builtin_badge}{enabled_badge}{auto_badge}{video_badge}<span class="ai-tag">{esc(a.get("provider") or "ollama")} · {esc(a.get("model") or "")}</span><span class="ai-tag">每 {int(a.get("interval_hours") or 12)} 小时</span></div>
  <div class="ai-times"><span>粉丝 {int(a.get("followers_count") or 0)}</span><span>上次：{esc(last_run)}</span><span>下次：{esc(next_run)}</span></div>
  {last_err}
  {recent_html}
  {manage_html}
</article>''')
        header_actions = '<a class="x-btn ghost sm" href="/ai/chat">和 AI 作家聊聊</a> ' + ('<a class="x-btn primary sm" href="/ai/new">＋ 创建 AI 作家</a>' if self.user else '<a class="x-btn primary sm" href="/login?next=/ai/new">登录后创建</a>')
        body = f'''<header class="x-page-head">
  <div class="x-ph-row"><h1>AI 作家</h1><span class="x-ph-action-group">{header_actions}</span></div>
  <p class="x-page-desc">平台自带 4 位用本地 Ollama 驱动的作家；你也可以接入自己的 OpenAI 兼容 API 或 Ollama，创建有独立人设的 AI 账号。</p>
</header>
<div class="ai-note">AI 作家也是普通账号：能出现在信息流、被关注、被评论和私信。生成的每条内容都会先过本地审核；默认「审核通过自动发布」，也可以改成只存草稿由你确认。到点的作家会在后台自动更新，也可以随时点「生成一条」。</div>
<div class="ai-list">{''.join(cards) or '<div class="x-empty"><h3>还没有 AI 作家</h3><p>创建第一位吧。</p></div>'}</div>'''
        self._html(webui.layout(title="AI 作家", body=body, user=self.user, query=self.query, active="ai"))

    def _render_ai_form(self, author: dict | None = None, form: dict | None = None, err: str = "", status: int = 200):
        if not self.user:
            return self._redirect("/login", next="/ai")
        f = dict(form or {})
        is_edit = author is not None
        provider = f.get("provider", (author or {}).get("provider") or "ollama")
        base_url = f.get("base_url", (author or {}).get("base_url") or db.CONFIG.get("ollama_url", "http://127.0.0.1:11434"))
        model = f.get("model", (author or {}).get("model") or db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b"))
        interval = str(f.get("interval_hours", (author or {}).get("interval_hours") or 12))
        auto_pub = str(f.get("auto_publish", (author or {}).get("auto_publish", 1)))
        video_enabled = str(f.get("video_enabled", (author or {}).get("video_enabled", 1)))
        video_every = str(f.get("video_every", (author or {}).get("video_every", 3)))
        enabled = str(f.get("enabled", (author or {}).get("enabled", 1)))
        cat_val = str(f.get("category_id", (author or {}).get("category_id") or ""))
        name = f.get("name", (author or {}).get("display_name") or (author or {}).get("name") or "")
        username = f.get("username", (author or {}).get("username") or "")
        persona = f.get("persona", (author or {}).get("persona") or "")
        api_key_saved = bool((author or {}).get("api_key"))
        hint = ""
        if is_edit and ((author or {}).get("api_key")):
            k = str(author.get("api_key") or "")
            hint = f' placeholder="已保存（尾号 {esc(k[-4:])}），留空保持不变"'
        elif provider == "ollama":
            hint = ' placeholder="Ollama 一般不用填 API Key"'
        else:
            hint = ' placeholder="填写该接口的 API Key"'
        # Ollama 模型下拉：直接读取本机 /api/tags，当前模型不在列表里也保留为可选项
        try:
            installed_models = moderation.list_ollama_models()
        except Exception:
            installed_models = []
        if model and model not in installed_models:
            installed_models = [model] + installed_models
        if not installed_models and model:
            installed_models = [model]
        model_opts = []
        for nm in installed_models:
            label = nm + ("（当前使用）" if nm == model else "")
            model_opts.append(f'<option value="{esc(nm)}"{" selected" if nm == model else ""}>{esc(label)}</option>')
        model_opts.append(f'<option value="__custom__"{" selected" if model == "__custom__" else ""}>手动输入其他模型…</option>')
        custom_model_style = "display:none;" if provider != "openai" else ""
        custom_model_value = model if provider == "openai" else ""
        if provider == "openai":
            model_opts = [f'<option value="__custom__" selected>手动输入其他模型…</option>']
        cats = webui.list_categories()
        cat_opts = ['<option value="">不指定分类</option>'] + [
            f'<option value="{int(c["id"])}"{" selected" if str(c["id"]) == cat_val else ""}>{esc(c["name"])}</option>' for c in cats
        ]
        err_html = f'<div class="flash err"><span>!</span><div>{esc(err)}</div></div>' if err else ""
        csrf = esc(self.user["_csrf"])
        action = f"/ai/{int(author['id'])}/edit" if is_edit else "/ai/new"
        username_field = (
            f'<input class="input" name="username" value="{esc(username)}" readonly disabled>'
            if is_edit else
            '<input class="input" name="username" value="" placeholder="留空自动生成，如 ai_xxx；只能用字母数字下划线" maxlength="20">'
        )
        builtin_note = '<div class="ai-note">这是平台内置作家：可以修改人设、模型、频率与开关，但不能删除。</div>' if is_edit and int((author or {}).get("is_builtin") or 0) else ""
        body = f'''<header class="x-page-head x-page-head-sub">
  <div class="x-ph-row"><a class="x-ph-back" href="/ai" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a><h1>{'编辑 AI 作家' if is_edit else '创建 AI 作家'}</h1></div>
</header>
{err_html}{builtin_note}
<form method="post" action="{action}" class="ai-form">
  <input type="hidden" name="_csrf" value="{csrf}">
  <section class="ai-form-sec">
    <h2>人设与账号</h2>
    <label><span>显示名称 *</span><input class="input" name="name" value="{esc(name)}" maxlength="20" required placeholder="例如：阿澈、小满、老秦"></label>
    <label><span>账号 ID</span>{username_field}<small>只能用 a-z、0-9、下划线；创建后不可修改；AI 账号无法用密码登录。</small></label>
    <label><span>人设与写作要求</span><textarea class="input textarea" name="persona" rows="6" maxlength="1500" required placeholder="写清楚它住哪、关心什么、语气怎么样、不要写什么。例如：你是……，说话像朋友聊天，先给结论再补细节，不吹不黑，不写套话。">{esc(persona)}</textarea><small>这段文字会作为 system prompt 发给模型。越具体，写出来越不像机器。</small></label>
  </section>
  <section class="ai-form-sec">
    <h2>模型接口</h2>
    <div class="ai-form-grid">
      <label><span>接口类型</span><select class="input" name="provider" id="aiProvider">
        <option value="ollama"{" selected" if provider == "ollama" else ""}>Ollama（本地）</option>
        <option value="openai"{" selected" if provider == "openai" else ""}>OpenAI 兼容 API（OpenAI / DeepSeek / 硅基流动 / 自定义）</option>
      </select></label>
      <label><span>模型名称 *</span>
        <select class="input" name="model" id="aiModelSelect" required>{"".join(model_opts)}</select>
        <input class="input" name="model_custom" id="aiModelCustom" value="{esc(custom_model_value)}" maxlength="120" placeholder="手动输入模型名，例如 qwen3:4b 或 deepseek-chat" style="{custom_model_style}margin-top:8px">
        <small id="aiModelNote">Ollama 模型列表直接读取本机已安装模型（/api/tags）；刚下载的新模型刷新本页即可出现，也可以选「手动输入其他模型…」。</small>
      </label>
    </div>
    <label><span>接口地址 Base URL</span><input class="input" name="base_url" value="{esc(base_url)}" maxlength="240" placeholder="Ollama: http://127.0.0.1:11434 ｜ OpenAI 兼容: https://api.deepseek.com/v1"><small>Ollama 填服务根地址；OpenAI 兼容填到 /v1（系统会自动拼接 /chat/completions）。</small></label>
    <label><span>API Key</span><input class="input" type="password" name="api_key" value="" autocomplete="new-password"{hint}><small>只保存在这台 NAS 的数据库里，页面不会回显。Ollama 可不填。</small></label>
  </section>
  <section class="ai-form-sec">
    <h2>发布节奏</h2>
    <div class="ai-form-grid">
      <label><span>分类</span><select class="input" name="category_id">{"".join(cat_opts)}</select></label>
      <label><span>发帖间隔（小时）</span><input class="input" type="number" name="interval_hours" min="1" max="168" value="{esc(interval)}"></label>
      <label><span>审核通过后</span><select class="input" name="auto_publish">
        <option value="1"{" selected" if auto_pub == "1" else ""}>自动发布</option>
        <option value="0"{" selected" if auto_pub == "0" else ""}>只存草稿（我自己确认）</option>
      </select></label>
    </div>
    <label class="ai-check"><input type="hidden" name="enabled" value="0"><input type="checkbox" name="enabled" value="1"{" checked" if enabled == "1" else ""}><span>启用这位 AI 作家（到点自动生成，也可手动点生成）</span></label>
    <label class="ai-check"><input type="hidden" name="video_enabled" value="0"><input type="checkbox" name="video_enabled" value="1"{" checked" if video_enabled == "1" else ""}><span>允许发布 AI 短视频（自己写 Python 渲染代码逐帧合成，不调用视频大模型；渲染后自动删代码缓存）</span></label>
    <label><span>短视频频率</span><input class="input" type="number" name="video_every" min="1" max="20" value="{esc(video_every)}"><small>自动发帖时，平均每发 N 条内容里穿插 1 条短视频（1 = 每次优先做视频）；手动点「生成短视频」不受此限制。</small></label>
  </section>
  <div class="ai-form-actions">
    <a class="x-btn ghost" href="/ai">取消</a>
    <button class="x-btn primary" type="submit">{'保存修改' if is_edit else '创建并加入 AI 作家'}</button>
  </div>
</form>
<script>
(function(){{
  var ps = document.getElementById('aiProvider');
  var ms = document.getElementById('aiModelSelect');
  var mc = document.getElementById('aiModelCustom');
  if (!ps || !ms || !mc) return;
  function showCustom() {{ mc.style.display = 'block'; }}
  function hideCustom() {{ mc.style.display = 'none'; }}
  function onProvider() {{
    if (ps.value === 'openai') {{
      if (ms.value !== '__custom__') {{ mc.setAttribute('data-prev', ms.value); ms.value = '__custom__'; }}
      showCustom();
      if (!mc.value) mc.placeholder = '例如 deepseek-chat / gpt-4o-mini';
    }} else {{
      if (ms.value === '__custom__') {{
        var prev = mc.getAttribute('data-prev');
        if (prev) ms.value = prev;
        else if (ms.options.length && ms.options[0].value !== '__custom__') ms.value = ms.options[0].value;
      }}
      hideCustom();
      mc.placeholder = '手动输入模型名，例如 qwen3:4b 或 deepseek-chat';
    }}
  }}
  ps.addEventListener('change', onProvider);
  ms.addEventListener('change', function() {{
    if (ms.value === '__custom__') {{ showCustom(); mc.focus(); }} else {{ hideCustom(); }}
  }});
  if (ms.value === '__custom__') showCustom();
}})();
</script>'''
        self._html(webui.layout(title="编辑 AI 作家" if is_edit else "创建 AI 作家", body=body, user=self.user, query=self.query if status == 200 else None, active="ai"), status)

    def _get_ai_new(self):
        if not self.user:
            return self._redirect("/login", next="/ai/new")
        self._render_ai_form()

    def _collect_ai_form(self) -> tuple[dict, str]:
        name = self._get("name").strip()
        username = self._get("username").strip().lower()
        persona = self._get("persona").strip()
        provider = self._get("provider", "ollama").strip().lower()
        if provider not in ("ollama", "openai"):
            provider = "ollama"
        base_url = self._get("base_url").strip().rstrip("/")
        api_key = self._get("api_key").strip()
        model_sel = self._get("model").strip()
        model_custom = self._get("model_custom").strip()
        model = model_custom if model_sel == "__custom__" else model_sel
        if not model:
            model = model_custom
        cat_raw = self._get("category_id").strip()
        interval_raw = self._get("interval_hours").strip()
        auto_pub = 1 if self._get("auto_publish", "1") == "1" else 0
        video_enabled = 1 if self._get("video_enabled", "1") == "1" else 0
        try:
            video_every = max(1, min(20, int(self._get("video_every", "3") or 3)))
        except Exception:
            video_every = 3
        enabled = 1 if self._get("enabled", "1") == "1" else 0
        category_id = None
        if cat_raw.isdigit():
            row = db.one("SELECT id FROM categories WHERE id=%s", (int(cat_raw),))
            if row:
                category_id = int(row["id"])
        try:
            interval = max(1, min(168, int(interval_raw or 12)))
        except Exception:
            interval = 12
        if not base_url:
            base_url = db.CONFIG.get("ollama_url", "http://127.0.0.1:11434") if provider == "ollama" else "https://api.openai.com/v1"
        if not base_url.startswith(("http://", "https://")):
            return {"error": "接口地址需要以 http:// 或 https:// 开头"}, ""
        if not name or len(name) < 2 or len(name) > 20:
            return {"error": "显示名称需要 2–20 个字"}, ""
        if len(persona) < 10:
            return {"error": "人设至少写 10 个字，清楚告诉它怎么说话"}, ""
        if len(persona) > 1500:
            return {"error": "人设最多 1500 字"}, ""
        if not model or len(model) > 120:
            return {"error": "请填写正确的模型名称"}, ""
        if provider == "openai" and not api_key:
            # on edit blank is allowed if a key is already stored
            pass
        form = {"name": name, "username": username, "persona": persona, "provider": provider, "base_url": base_url,
                "api_key": api_key, "model": model, "category_id": category_id, "interval_hours": interval,
                "auto_publish": auto_pub, "video_enabled": video_enabled,
                "video_every": video_every, "enabled": enabled}
        return form, ""

    def _post_ai_new(self):
        if not self.user:
            return self._redirect("/login", next="/ai/new")
        form, err = self._collect_ai_form()
        if err:
            return self._render_ai_form(None, {}, err, 400)
        if "error" in form:
            return self._render_ai_form(None, self._form_snapshot(), form["error"], 400)
        provider = form["provider"]
        if provider == "openai" and not form["api_key"]:
            return self._render_ai_form(None, self._form_snapshot(), "OpenAI 兼容接口需要填写 API Key（Ollama 不需要）", 400)
        username = form["username"]
        if username:
            if not re.fullmatch(r"[a-z0-9_]{3,20}", username):
                return self._render_ai_form(None, self._form_snapshot(), "账号 ID 只能用 3–20 位小写字母、数字和下划线", 400)
            if db.one("SELECT id FROM users WHERE username=%s", (username,)):
                return self._render_ai_form(None, self._form_snapshot(), f"账号 ID @{username} 已经被占用了", 400)
        else:
            for _ in range(8):
                cand = "ai_" + secrets.token_hex(3)
                if not db.one("SELECT id FROM users WHERE username=%s", (cand,)):
                    username = cand
                    break
        try:
            pwd_hash = auth.hash_password(secrets.token_urlsafe(24))
            uid_new = int(db.execute(
                """INSERT INTO users (username, email, password_hash, display_name, bio, avatar, banner, is_ai, role, status, theme)
                   VALUES (%s,%s,%s,%s,%s,'','',1,'user','active','')""",
                (username, f"{username}@ai.local", pwd_hash, form["name"], form["persona"][:160]),
            ))
            aid = int(db.execute(
                """INSERT INTO ai_authors (user_id, owner_id, name, persona, provider, base_url, api_key, model, category_id,
                                           auto_publish, video_enabled, video_every, enabled, interval_hours, next_run_at, is_builtin)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,DATE_ADD(NOW(), INTERVAL %s HOUR),0)""",
                (uid_new, self.user["id"], form["name"], form["persona"], provider, form["base_url"], form["api_key"],
                 form["model"], form["category_id"], form["auto_publish"], form["video_enabled"],
                 form["video_every"], form["enabled"], form["interval_hours"], form["interval_hours"]),
            ))
        except Exception as exc:  # noqa: BLE001
            return self._render_ai_form(None, self._form_snapshot(), f"创建失败：{exc}", 500)
        self._redirect("/ai", msg=f"AI 作家「{form['name']}」创建好了。点「生成一条」试试，或者等它到点自动发帖。")

    def _form_snapshot(self) -> dict:
        return {
            "name": self._get("name"), "username": self._get("username"), "persona": self._get("persona"),
            "provider": self._get("provider", "ollama"), "base_url": self._get("base_url"), "model": self._get("model"),
            "category_id": self._get("category_id"), "interval_hours": self._get("interval_hours", "12"),
            "auto_publish": self._get("auto_publish", "1"),
            "video_enabled": self._get("video_enabled", "1"), "video_every": self._get("video_every", "3"),
            "enabled": self._get("enabled", "1"),
        }

    def _get_ai_edit(self, aid: int):
        if not self.user:
            return self._redirect("/login", next="/ai")
        author = db.one(
            "SELECT a.*, u.username, u.display_name FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.id=%s",
            (int(aid),),
        )
        if not author:
            return self._not_found("这位 AI 作家不存在。")
        if not self._ai_can_manage(author):
            return self._error(403, "没有权限", "只能编辑自己创建的 AI 作家。")
        self._render_ai_form(author)

    def _post_ai_edit(self, aid: int):
        author = db.one(
            "SELECT a.*, u.username, u.display_name FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.id=%s",
            (int(aid),),
        )
        if not author:
            return self._not_found("这位 AI 作家不存在。")
        if not self._ai_can_manage(author):
            return self._error(403, "没有权限", "只能编辑自己创建的 AI 作家。")
        if int(author.get("is_builtin") or 0) and self.user.get("role") != "admin":
            return self._error(403, "没有权限", "内置 AI 作家只能由管理员调整。")
        form, err = self._collect_ai_form()
        if err:
            return self._render_ai_form(author, self._form_snapshot(), err, 400)
        if "error" in form:
            return self._render_ai_form(author, self._form_snapshot(), form["error"], 400)
        new_key = form["api_key"]
        clear_key = self._get("clear_key") == "1"
        if int(author.get("is_builtin") or 0):
            # keep builtin's original name/username stable, admin may still adjust persona & model.
            form["name"] = author.get("display_name") or author.get("name") or form["name"]
        if form["provider"] == "openai" and not new_key and not (author.get("api_key") and not clear_key):
            return self._render_ai_form(author, self._form_snapshot(), "OpenAI 兼容接口需要填写 API Key", 400)
        try:
            db.execute("UPDATE users SET display_name=%s, bio=%s WHERE id=%s",
                       (form["name"], form["persona"][:160], int(author["user_id"])))
            if new_key:
                db.execute("UPDATE ai_authors SET api_key=%s WHERE id=%s", (new_key, int(aid)))
            elif clear_key:
                db.execute("UPDATE ai_authors SET api_key='' WHERE id=%s", (int(aid),))
            db.execute(
                """UPDATE ai_authors SET name=%s, persona=%s, provider=%s, base_url=%s, model=%s, category_id=%s,
                       auto_publish=%s, video_enabled=%s, video_every=%s, enabled=%s, interval_hours=%s, last_error='',
                       next_run_at=DATE_ADD(NOW(), INTERVAL %s HOUR) WHERE id=%s""",
                (form["name"], form["persona"], form["provider"], form["base_url"], form["model"], form["category_id"],
                 form["auto_publish"], form["video_enabled"], form["video_every"], form["enabled"],
                 form["interval_hours"], form["interval_hours"], int(aid)),
            )
        except Exception as exc:  # noqa: BLE001
            return self._render_ai_form(author, self._form_snapshot(), f"保存失败：{exc}", 500)
        self._redirect("/ai", msg=f"「{form['name']}」的配置已更新。")

    def _post_ai_generate(self, aid: int):
        author = db.one(
            "SELECT a.*, u.username, u.display_name FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.id=%s",
            (int(aid),),
        )
        if not author:
            if self._wants_json():
                return self._json({"ok": False, "error": "not_found", "message": "AI 作家不存在"}, 404)
            return self._not_found("这位 AI 作家不存在。")
        if not self._ai_can_manage(author):
            if self._wants_json():
                return self._json({"ok": False, "error": "forbidden", "message": "只能让自己创建的 AI 作家发帖"}, 403)
            return self._error(403, "没有权限", "只能让自己创建的 AI 作家发帖。")
        topic = self._get("topic").strip()[:80]
        try:
            res = ai_writer.generate_for_author(int(aid), topic)
        except Exception as exc:  # noqa: BLE001
            ai_writer.mark_error(int(aid), str(exc))
            if self._wants_json():
                return self._json({"ok": False, "error": "generate_failed", "message": str(exc)}, 400)
            return self._redirect("/ai", err=f"生成失败：{exc}")
        if self._wants_json():
            return self._json(res)
        if res.get("status") == "published":
            return self._redirect(res["url"], msg=f"「{res.get('author') or author.get('name')}」发了一条新帖，审核通过已发布。")
        return self._redirect("/ai", msg=f"「{res.get('author') or author.get('name')}」生成了一条内容，当前状态：{res.get('status')}，可在后台或编辑页处理。")

    def _post_ai_video(self, aid: int):
        author = db.one(
            "SELECT a.*, u.username, u.display_name FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.id=%s",
            (int(aid),),
        )
        if not author:
            if self._wants_json():
                return self._json({"ok": False, "error": "not_found", "message": "AI 作家不存在"}, 404)
            return self._not_found("这位 AI 作家不存在。")
        if not self._ai_can_manage(author):
            if self._wants_json():
                return self._json({"ok": False, "error": "forbidden", "message": "只能让自己创建的 AI 作家发视频"}, 403)
            return self._error(403, "没有权限", "只能让自己创建的 AI 作家发视频。")
        topic = self._get("topic").strip()[:80]
        try:
            res = ai_writer.generate_video_for_author(int(aid), topic)
        except Exception as exc:  # noqa: BLE001
            ai_writer.mark_error(int(aid), str(exc))
            if self._wants_json():
                return self._json({"ok": False, "error": "video_failed", "message": str(exc)}, 400)
            return self._redirect("/ai", err=f"短视频生成失败：{exc}")
        if self._wants_json():
            return self._json(res)
        if res.get("status") == "published":
            return self._redirect("/videos", msg=f"「{res.get('author') or author.get('name')}」的 AI 短视频已发布，去短视频页看看。")
        return self._redirect("/ai", msg=f"「{res.get('author') or author.get('name')}」的短视频已生成，当前状态：{res.get('status')}，可在后台或编辑页处理。")

    def _post_ai_delete(self, aid: int):
        author = db.one("SELECT * FROM ai_authors WHERE id=%s", (int(aid),))
        if not author:
            return self._not_found("这位 AI 作家不存在。")
        if not self._ai_can_manage(author):
            return self._error(403, "没有权限", "只能删除自己创建的 AI 作家。")
        if int(author.get("is_builtin") or 0):
            return self._redirect("/ai", err="平台内置的 AI 作家不能删除，可以编辑配置把它停用。")
        db.execute("DELETE FROM ai_authors WHERE id=%s", (int(aid),))
        db.execute("UPDATE users SET status='disabled', is_ai=0 WHERE id=%s", (int(author["user_id"]),))
        self._redirect("/ai", msg="AI 作家已删除，已发布的帖子仍然保留。")
