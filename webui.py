#!/usr/bin/env python3
"""Shared HTML rendering and helpers for 琮盉 (CONGHE)."""
from __future__ import annotations

import hashlib
import html
import json
import re
import time
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlencode

import markdown as md_lib

import db
import plugins
import themes

BASE_DIR = Path(__file__).resolve().parent
PULSE_DIR = (BASE_DIR / db.CONFIG.get("pulse_dir", "../today-pulse")).resolve()
SITE_URL = (db.CONFIG.get("site_url") or "").rstrip("/")


def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def q1(query, key, default=""):
    if not query:
        return default
    vals = query.get(key)
    if not vals:
        return default
    return vals[0]


def qint(query, key, default=1, lo=1, hi=100000):
    try:
        return max(lo, min(hi, int(q1(query, key, str(default)))))
    except Exception:
        return default


def post_url(slug: str) -> str:
    return "/post/" + quote(str(slug), safe="")


def user_url(username: str) -> str:
    return "/user/" + quote(str(username), safe="")


def category_url(slug: str) -> str:
    return "/category/" + quote(str(slug), safe="")


def tag_url(slug: str) -> str:
    return "/tag/" + quote(str(slug), safe="")


def fmt_dt(value, fmt="%Y-%m-%d %H:%M") -> str:
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S")
        except Exception:
            return value[:16]
    if isinstance(value, datetime):
        return value.strftime(fmt)
    return str(value)[:16]


def time_ago(value) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S")
        except Exception:
            return str(value)[:10]
    diff = (datetime.now() - value).total_seconds()
    if diff < 0:
        diff = 0
    if diff < 60:
        return "刚刚"
    if diff < 3600:
        return f"{int(diff // 60)} 分钟前"
    if diff < 86400:
        return f"{int(diff // 3600)} 小时前"
    if diff < 86400 * 7:
        return f"{int(diff // 86400)} 天前"
    return value.strftime("%Y-%m-%d")


def fmt_num(n) -> str:
    try:
        n = int(n)
    except Exception:
        return str(n)
    if n >= 10000:
        return f"{n / 10000:.1f}w"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


# ---------------------------------------------------------------- Markdown & sanitize
ALLOWED_TAGS = {
    "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "code",
    "ul", "ol", "li", "strong", "b", "em", "i", "del", "s", "a", "img", "table", "thead",
    "tbody", "tr", "th", "td", "span", "div", "sup", "sub", "input", "section", "details", "summary",
}
VOID_TAGS = {"br", "hr", "img", "input"}
ALLOWED_ATTRS = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title", "loading"},
    "code": {"class"},
    "pre": {"class"},
    "span": {"class"},
    "div": {"class"},
    "section": {"class"},
    "th": {"align", "colspan", "rowspan"},
    "td": {"align", "colspan", "rowspan"},
    "ol": {"start"},
    "input": {"type", "checked", "disabled"},
}


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[str] = []
        self.skip_depth = 0

    def _safe_url(self, url: str, tag: str) -> bool:
        u = (url or "").strip()
        low = u.lower()
        if not u:
            return False
        if low.startswith(("javascript:", "vbscript:", "data:")):
            return False
        if tag == "img":
            return low.startswith(("http://", "https://", "/"))
        return low.startswith(("http://", "https://", "/", "#", "mailto:")) or (":" not in u)

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style", "iframe", "object", "embed", "form", "textarea", "select", "button"):
            self.skip_depth += 1
            return
        if self.skip_depth or tag not in ALLOWED_TAGS:
            return
        allowed = ALLOWED_ATTRS.get(tag, set())
        clean = []
        for k, v in attrs:
            k = (k or "").lower()
            if k not in allowed:
                continue
            v = v or ""
            if k in ("href", "src") and not self._safe_url(v, tag):
                continue
            if k == "class" and not re.fullmatch(r"[A-Za-z0-9_\-\s]{0,120}", v):
                continue
            clean.append((k, v))
        if tag == "a":
            href = dict(clean).get("href", "")
            if href.startswith(("http://", "https://")):
                clean = [(k, v) for k, v in clean if k not in ("rel", "target")]
                clean.extend([("target", "_blank"), ("rel", "nofollow noopener ugc")])
        if tag == "input":
            typ = dict(clean).get("type", "")
            if typ != "checkbox":
                return
            return
        attr_s = "".join(f' {k}="{esc(v)}"' for k, v in clean)
        self.out.append(f"<{tag}{attr_s}>")
        if tag not in VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if tag in VOID_TAGS:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style", "iframe", "object", "embed", "form", "textarea", "select", "button"):
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth or tag not in ALLOWED_TAGS or tag in VOID_TAGS:
            return
        if tag in self.stack:
            while self.stack:
                top = self.stack.pop()
                self.out.append(f"</{top}>")
                if top == tag:
                    break

    def handle_data(self, data):
        if self.skip_depth:
            return
        self.out.append(html.escape(data, quote=False))

    def handle_comment(self, data):
        return


def sanitize_html(raw: str) -> str:
    parser = _Sanitizer()
    try:
        parser.feed(raw or "")
        parser.close()
    except Exception:
        return "<p>" + esc(raw or "") + "</p>"
    if parser.stack:
        parser.out.extend(f"</{t}>" for t in reversed(parser.stack))
    return "".join(parser.out)


MD_EXTENSIONS = ["extra", "nl2br", "sane_lists", "toc"]


def markdown_render(text: str) -> str:
    try:
        conv = md_lib.Markdown(extensions=MD_EXTENSIONS, output_format="html")
        raw = conv.convert(text or "")
    except Exception:
        raw = "<p>" + esc(text or "").replace("\n", "<br>") + "</p>"
    return sanitize_html(raw)


def slugify_title(title: str) -> str:
    s = str(title or "").strip().lower()
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", s).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    return s[:72] or "post"


def excerpt_from_content(content: str, limit: int = 160) -> str:
    t = re.sub(r"```.*?```", " ", content or "", flags=re.S)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"[#>*`~_\-|]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit]


# ---------------------------------------------------------------- Pulse snapshot
_pulse_cache = {"mtime": 0.0, "data": None}
_stats_cache = {"at": 0.0, "data": None}


def read_pulse_snapshot() -> dict | None:
    p = PULSE_DIR / "data" / "snapshot.json"
    try:
        mt = p.stat().st_mtime
        if _pulse_cache["data"] is not None and _pulse_cache["mtime"] == mt:
            return _pulse_cache["data"]
        data = json.loads(p.read_text(encoding="utf-8"))
        _pulse_cache["mtime"] = mt
        _pulse_cache["data"] = data
        return data
    except Exception:
        return None


def pulse_brief() -> dict | None:
    snap = read_pulse_snapshot()
    if not snap:
        return None
    w = snap.get("weather") or {}
    cur = w.get("current") or {}
    today = w.get("today") or {}
    air = snap.get("air") or w.get("air") or {}
    meta = snap.get("meta") or {}
    brief = snap.get("briefing") or {}
    loc = snap.get("location") or {}
    return {
        "date_cn": snap.get("date_cn") or snap.get("date") or "",
        "weekday": snap.get("weekday") or "",
        "city": w.get("city") or loc.get("name") or "",
        "condition": cur.get("condition") or today.get("condition") or "",
        "icon": cur.get("icon") or today.get("icon") or "🌡️",
        "temp": cur.get("temp"),
        "feels": cur.get("feels_like"),
        "min": today.get("min"),
        "max": today.get("max"),
        "aqi": air.get("aqi"),
        "air_level": air.get("level") or "",
        "air_color": air.get("color") or "",
        "headline": brief.get("headline") or "",
        "articles": meta.get("articles") or 0,
        "hot_items": meta.get("hot_items") or 0,
        "source_ok": meta.get("source_ok") or 0,
        "source_total": meta.get("source_total") or 0,
        "generated_at": snap.get("generated_at") or "",
    }


def site_stats() -> dict:
    if time.time() - _stats_cache["at"] < 4 and _stats_cache["data"]:
        return _stats_cache["data"]
    data = {
        "posts": db.scalar("SELECT COUNT(*) FROM posts WHERE status='published'"),
        "users": db.scalar("SELECT COUNT(*) FROM users WHERE status='active'"),
        "comments": db.scalar("SELECT COUNT(*) FROM comments WHERE status='approved'"),
        "likes": db.scalar("SELECT COUNT(*) FROM likes"),
        "categories": db.scalar("SELECT COUNT(*) FROM categories"),
    }
    _stats_cache["at"] = time.time()
    _stats_cache["data"] = data
    return data


def list_categories() -> list[dict]:
    return db.query(
        """SELECT c.*, (SELECT COUNT(*) FROM posts p WHERE p.category_id=c.id AND p.status='published') AS post_count
           FROM categories c ORDER BY c.sort_order ASC, c.id ASC"""
    )


def unread_counts(user_id: int) -> tuple[int, int]:
    msgs = db.scalar("SELECT COUNT(*) FROM messages WHERE recipient_id=%s AND read_at IS NULL", (user_id,))
    notes = db.scalar("SELECT COUNT(*) FROM notifications WHERE user_id=%s AND is_read=0", (user_id,))
    return int(msgs), int(notes)


# ---------------------------------------------------------------- Components
def avatar_html(u: dict | None, size: str = "md") -> str:
    u = u or {}
    name = u.get("display_name") or u.get("username") or "客"
    initial = esc(name[:1].upper())
    av = u.get("avatar") or ""
    if av.startswith("/uploads/avatars/"):
        return f'<img class="avatar avatar-{size}" src="{esc(av)}" alt="{esc(name)} 的头像" loading="lazy">'
    hue = int(hashlib.md5(str(u.get("username") or name).encode("utf-8")).hexdigest()[:4], 16) % 360
    return f'<span class="avatar avatar-{size} avatar-fallback" style="--av-h:{hue}" aria-hidden="true">{initial}</span>'


def author_chip(u: dict, size: str = "sm") -> str:
    return (
        f'<a class="author-chip" href="{user_url(u.get("username", ""))}">'
        f'{avatar_html(u, size)}<span class="author-name">{esc(u.get("display_name") or u.get("username") or "匿名")}</span></a>'
    )


def category_pill(post_or_cat: dict) -> str:
    name = post_or_cat.get("category_name") or "未分类"
    slug = post_or_cat.get("category_slug") or ""
    color = post_or_cat.get("category_color") or "#42e8ff"
    if slug:
        return f'<a class="cat-pill" style="--cat:{esc(color)}" href="{category_url(slug)}">{esc(name)}</a>'
    return f'<span class="cat-pill" style="--cat:{esc(color)}">{esc(name)}</span>'


def post_card(post: dict, index: int = 0, featured: bool = False) -> str:
    color = post.get("category_color") or "#42e8ff"
    cover = post.get("cover") or ""
    glyph = esc((post.get("category_name") or post.get("title") or "琮")[:1])
    if cover:
        cover_html = f'<img src="{esc(cover)}" alt="{esc(post.get("title", ""))}" loading="lazy">'
    else:
        cover_html = (
            f'<div class="cover-art" style="--cat:{esc(color)};--tilt:{index * 7}deg">'
            f'<div class="cover-grid"></div><span class="cover-glyph">{glyph}</span>'
            f'<span class="cover-caption">{esc(post.get("category_name") or "CONGHE")} / {esc(str(post.get("published_at") or "")[:10])}</span></div>'
        )
    author = {
        "username": post.get("author_username", ""), "display_name": post.get("author_name", ""),
        "avatar": post.get("author_avatar", ""),
    }
    badges = ""
    if post.get("is_pinned"):
        badges += '<span class="badge pin">📌 置顶</span>'
    if featured:
        badges += '<span class="badge hot">✨ 精选</span>'
    if post.get("status") and post.get("status") != "published":
        badges += f'<span class="badge status-{esc(post.get("status"))}">{esc(_status_label(post.get("status")))}</span>'
    return f'''<article class="post-card card{' featured' if featured else ''}" style="--cat:{esc(color)}">
  <a class="post-cover" href="{post_url(post.get("slug", ""))}" aria-label="{esc(post.get("title", ""))}">{cover_html}</a>
  <div class="post-body">
    <div class="post-kicker">{category_pill(post)}{badges}</div>
    <h2 class="post-title"><a href="{post_url(post.get("slug", ""))}">{esc(post.get("title", ""))}</a></h2>
    <p class="post-excerpt">{esc(post.get("excerpt") or excerpt_from_content(post.get("content", "")))}</p>
    <div class="post-meta">
      {author_chip(author, "sm")}
      <span class="meta-dot">·</span><span class="meta-item" title="{esc(fmt_dt(post.get("published_at") or post.get("created_at")))}">{esc(time_ago(post.get("published_at") or post.get("created_at")))}</span>
      <span class="meta-spacer"></span>
      <span class="meta-item" title="阅读">👁 {fmt_num(post.get("views", 0))}</span>
      <span class="meta-item" title="点赞">♥ {fmt_num(post.get("likes_count", 0))}</span>
      <span class="meta-item" title="评论">💬 {fmt_num(post.get("comments_count", 0))}</span>
    </div>
  </div>
</article>'''


def _status_label(status: str) -> str:
    return {
        "published": "已发布", "pending": "待审核", "draft": "草稿", "rejected": "未通过",
        "approved": "已通过", "active": "正常", "banned": "已封禁",
    }.get(status or "", status or "")


def pagination_html(page: int, total_pages: int, base: str, params: dict | None = None) -> str:
    if total_pages <= 1:
        return ""
    params = {k: v for k, v in (params or {}).items() if v not in (None, "")}

    def link(p):
        q = dict(params)
        q["page"] = p
        return base + "?" + urlencode(q)

    out = ['<nav class="pagination" aria-label="分页">']
    if page > 1:
        out.append(f'<a class="page-btn" href="{esc(link(page - 1))}">← 上一页</a>')
    else:
        out.append('<span class="page-btn disabled">← 上一页</span>')
    nums = sorted(set([1, total_pages] + list(range(max(1, page - 2), min(total_pages, page + 2) + 1))))
    prev = 0
    for n in nums:
        if n - prev > 1:
            out.append('<span class="page-gap">…</span>')
        if n == page:
            out.append(f'<span class="page-btn current">{n}</span>')
        else:
            out.append(f'<a class="page-btn" href="{esc(link(n))}">{n}</a>')
        prev = n
    if page < total_pages:
        out.append(f'<a class="page-btn" href="{esc(link(page + 1))}">下一页 →</a>')
    else:
        out.append('<span class="page-btn disabled">下一页 →</span>')
    out.append("</nav>")
    return "".join(out)


def pulse_mini_card() -> str:
    b = pulse_brief()
    if not b:
        return '''<section class="card pulse-mini">
  <div class="pulse-mini-head"><span class="live-dot"></span><span>今日脉冲</span><small>TODAY PULSE</small></div>
  <p class="pulse-empty">情报面板正在预热，稍后刷新即可看到今日全网简报。</p>
  <a class="btn ghost sm block" href="/pulse">进入情报面板 →</a>
</section>'''
    temp_txt = f"{b['temp']}℃" if isinstance(b.get("temp"), (int, float)) else "—"
    range_txt = ""
    if isinstance(b.get("min"), (int, float)) and isinstance(b.get("max"), (int, float)):
        range_txt = f"{b['min']:.0f} ~ {b['max']:.0f}℃"
    air_txt = ""
    if b.get("aqi"):
        air_txt = f'<span class="air-chip" style="--air:{esc(b.get("air_color") or "#42e8ff")}">空气 {esc(b.get("aqi"))} · {esc(b.get("air_level") or "")}</span>'
    return f'''<section class="card pulse-mini">
  <div class="pulse-mini-head"><span class="live-dot"></span><span>今日脉冲</span><small>TODAY PULSE</small></div>
  <div class="pulse-date">{esc(b.get("date_cn") or b.get("date") or "今日")} <span>{esc(b.get("weekday") or "")}</span></div>
  <div class="pulse-weather">
    <span class="pw-icon">{esc(b.get("icon") or "🌡️")}</span>
    <div><strong>{esc(b.get("city") or "本地")} · {esc(b.get("condition") or "")}</strong>
    <small>当前 {temp_txt} {("· " + range_txt) if range_txt else ""}</small></div>
  </div>
  {f'<div class="pulse-air">{air_txt}</div>' if air_txt else ''}
  <p class="pulse-headline">{esc(b.get("headline") or "今日简报已生成，点击查看全部内容。")}</p>
  <div class="pulse-mini-stats">
    <span><b>{esc(b.get("articles"))}</b>篇情报</span>
    <span><b>{esc(b.get("hot_items"))}</b>条热榜</span>
    <span><b>{esc(b.get("source_ok"))}/{esc(b.get("source_total"))}</b>信源</span>
  </div>
  <a class="btn primary sm block" href="/pulse">进入情报面板 →</a>
</section>'''


def sidebar(user: dict | None = None, categories: list[dict] | None = None, extra_widgets: list[str] | None = None) -> str:
    cats = categories if categories is not None else list_categories()
    st = site_stats()
    cat_rows = "".join(
        f'<a class="side-cat" href="{category_url(c["slug"])}"><span class="cat-dot" style="--cat:{esc(c["color"])}"></span>'
        f'<span class="side-cat-name">{esc(c["name"])}</span><span class="side-cat-count">{int(c["post_count"] or 0)}</span></a>'
        for c in cats
    )
    plugin_widgets = []
    try:
        plugin_widgets = list(extra_widgets if extra_widgets is not None else plugins.sidebar_widgets(user=user))
    except Exception:
        plugin_widgets = []
    return f'''<aside class="sidebar">
{pulse_mini_card()}
<section class="card side-card">
  <div class="side-title">分类频道 <small>CHANNELS</small></div>
  <div class="side-cats">{cat_rows or '<p class="muted">暂无分类</p>'}</div>
</section>
<section class="card side-card">
  <div class="side-title">小站数据 <small>STATS</small></div>
  <div class="stat-grid">
    <div class="stat-cell"><b>{fmt_num(st["posts"])}</b><span>篇文章</span></div>
    <div class="stat-cell"><b>{fmt_num(st["users"])}</b><span>位成员</span></div>
    <div class="stat-cell"><b>{fmt_num(st["comments"])}</b><span>条评论</span></div>
    <div class="stat-cell"><b>{fmt_num(st["likes"])}</b><span>次点赞</span></div>
  </div>
</section>
{"".join(plugin_widgets)}
<section class="card side-card side-cta">
  <div class="side-title">开始写作 <small>WRITE</small></div>
  <p class="muted small">把你的想法投进琮盉，小模型审核通过后立即发布。</p>
  <a class="btn primary sm block" href="/write">✍️ 写文章</a>
</section>
</aside>'''


# ---------------------------------------------------------------- Layout
def layout(*, title: str, body: str, user: dict | None = None, page: dict | None = None,
           query: dict | None = None, active: str = "", main_class: str = "", extra_head: str = "",
           wide: bool = False, hide_rail: bool = False, rail: bool | None = None) -> str:
    """X-style shell: left nav (desktop) + center column + right rail (desktop) + bottom nav (mobile)."""
    import social_ui  # lazy import to avoid a module cycle at import time

    settings = db.settings()
    theme = themes.active_theme(user.get("theme") if user else None)
    site_name = settings.get("site_name", "琮盉")
    page = dict(page or {})
    page.setdefault("title", title)
    page.setdefault("description", settings.get("site_description", ""))
    page.setdefault("keywords", settings.get("site_keywords", ""))
    doc_title = title if site_name in title else f"{title} · {site_name}"
    try:
        head_plugins = plugins.apply_filter("head_extra", "", page=page, user=user, settings=settings)
    except Exception:
        head_plugins = ""
    try:
        footer_plugins = plugins.apply_filter("footer_extra", "", user=user, settings=settings)
    except Exception:
        footer_plugins = ""
    theme_head = ""
    if theme.get("has_css"):
        theme_head += f'<link rel="stylesheet" href="/theme-assets/{esc(theme["slug"])}/theme.css?v=1">'
    if theme.get("has_js"):
        theme_head += f'<script src="/theme-assets/{esc(theme["slug"])}/theme.js?v=1" defer></script>'
    theme_vars = f":root{{{theme['css_vars']}}}" if theme.get("css_vars") else ""
    csrf = (user or {}).get("_csrf", "")

    flash_html = ""
    if query:
        msg = q1(query, "msg")
        err = q1(query, "err")
        if msg:
            flash_html += f'<div class="flash ok" role="status"><span>✓</span><div>{esc(msg)}</div></div>'
        if err:
            flash_html += f'<div class="flash err" role="alert"><span>!</span><div>{esc(err)}</div></div>'

    legacy_head = body[:3500]
    legacy = any(m in legacy_head for m in (
        'class="page-hero', 'class="messages-layout', 'class="admin-', 'class="editor-',
        'class="themes-page', 'class="plugins-page', 'class="auth-', 'class="settings-',
        'class="profile-hero', 'class="error-hero', 'class="layout with-sidebar',
    ))
    wide_eff = bool(wide or legacy)
    if rail is None:
        use_rail = (not wide_eff) and active in (
            "home", "explore", "post", "profile", "bookmarks", "notifications", "ai", "pulse-read", "pulse-hot",
        )
    else:
        use_rail = bool(rail) and not hide_rail
    if hide_rail:
        use_rail = False

    page_titles = {
        "home": "首页", "videos": "短视频", "explore": "探索", "notifications": "通知", "messages": "私信", "bookmarks": "书签",
        "ai": "AI 作家", "ai-chat": "AI 写作对话", "pulse": "今日热点", "pulse-read": "热点阅读", "pulse-hot": "热点阅读",
        "themes": "主题", "plugins": "插件", "users": "成员", "admin": "管理后台", "profile": "个人主页",
        "post": "帖子", "compose": "发帖", "write": "写长文", "settings": "设置",
    }
    mobile_title = page_titles.get(active, site_name)
    if active == "profile" and user:
        mobile_title = user.get("display_name") or user.get("username") or "个人主页"

    center_cls = "x-center" + (" x-wide" if wide_eff else "") + ((" " + main_class) if main_class else "")
    app_cls = "x-app" + ("" if use_rail else " x-no-rail")
    right_html = social_ui.right_rail(user) if use_rail else ""
    left_html = social_ui.left_nav(user, active, csrf)
    show_mobile_top = not (active != "home" and 'class="x-page-head' in body)
    mobile_top = social_ui.mobile_top(user, mobile_title, active) if show_mobile_top else ""
    bottom = social_ui.bottom_nav(user, active)

    return f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#ffffff">
<meta name="csrf-token" content="{esc(csrf)}">
<title>{esc(doc_title)}</title>
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
<link rel="alternate" type="application/rss+xml" title="{esc(site_name)} RSS" href="/feed">
<link rel="stylesheet" href="/static/style.css?v=1">
<style>{theme_vars}</style>
{theme_head}
<link rel="stylesheet" href="/static/x.css?v=8">
{head_plugins}
{extra_head}
</head>
<body class="theme-{esc(theme["slug"])} x-body x-active-{esc(active or "none")}" data-authed="{"1" if user else "0"}">
<a class="skip-link" href="#main">跳到正文</a>
<div class="{app_cls}">
  <aside class="x-left" aria-label="侧边导航">
    <div class="x-left-inner">{left_html}</div>
  </aside>
  <div class="x-micro">
    {mobile_top}
    <main id="main" class="{center_cls}" tabindex="-1">
      {flash_html}
      {body}
    </main>
  </div>
  {f'<aside class="x-right" aria-label="推荐与趋势">{right_html}</aside>' if use_rail else ''}
</div>
{bottom}
<div id="toast" class="toast" role="status" aria-live="polite"></div>
<script src="/static/app.js?v=8" defer></script>
{footer_plugins}
</body>
</html>'''


def simple_page(user, title, heading, text, icon="🛸", extra_html="") -> str:
    body = f'''<section class="error-hero card">
  <div class="error-icon">{icon}</div>
  <h1>{esc(heading)}</h1>
  <p>{esc(text)}</p>
  {extra_html}
  <div class="error-actions"><a class="btn primary" href="/">返回首页</a><a class="btn ghost" href="/pulse">看看今日脉冲</a></div>
</section>'''
    return layout(title=title, body=body, user=user, active="")