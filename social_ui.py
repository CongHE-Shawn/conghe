#!/usr/bin/env python3
"""X-style UI building blocks for 琮盉 (icons, nav, right rail, post cards)."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from urllib.parse import quote

import db
import realname
import social_extra
import webui
from webui import esc

_ICON_PATHS = {
    "home": '<path d="M3 10.8 12 3l9 7.8V21H3z"/><path d="M9 21v-7h6v7"/>',
    "explore": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>',
    "bell": '<path d="M18 8a6 6 0 1 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M10 21h4"/>',
    "mail": '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="m3 7 9 6 9-6"/>',
    "bookmark": '<path d="M6 3h12v18l-6-4-6 4z"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    "sparkles": '<path d="m12 3 1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="m19 15 .8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
    "flame": '<path d="M12 2c1.5 4 5 5.5 5 10a5 5 0 0 1-10 0c0-2 1-3.5 2-4.5.3 1.4 1 2.3 2 2.8C10.5 7 11 4.5 12 2z"/>',
    "more": '<circle cx="5" cy="12" r="1.4" fill="currentColor"/><circle cx="12" cy="12" r="1.4" fill="currentColor"/><circle cx="19" cy="12" r="1.4" fill="currentColor"/>',
    "reply": '<path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H8l-5 3V11.5A8.5 8.5 0 0 1 11.5 3h1A8.5 8.5 0 0 1 21 11.5z"/>',
    "repost": '<path d="m17 2 4 4-4 4"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/>',
    "heart": '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.6l-1-1a5.5 5.5 0 0 0-7.8 7.8l1 1L12 21l7.8-7.6 1-1a5.5 5.5 0 0 0 0-7.8z"/>',
    "share": '<path d="M12 3v12"/><path d="m7 8 5-5 5 5"/><path d="M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6"/>',
    "views": '<path d="M4 20V10"/><path d="M10 20V4"/><path d="M16 20v-7"/><path d="M2 20h20"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6v.2h-4V21a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H2.8v-4H3a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1a1.7 1.7 0 0 0 1.9.3A1.7 1.7 0 0 0 10 3V2.8h4V3a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1h.2v4H21a1.7 1.7 0 0 0-1.6 1z"/>',
    "logout": '<path d="M10 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h5"/><path d="M15 17l5-5-5-5"/><path d="M20 12H9"/>',
    "compose": '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z"/>',
    "admin": '<path d="M12 2 4 5v6c0 5 3.4 8.8 8 11 4.6-2.2 8-6 8-11V5z"/><path d="m9 12 2 2 4-4"/>',
    "users": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.9"/><path d="M16 3.1a4 4 0 0 1 0 7.8"/>',
    "palette": '<circle cx="12" cy="12" r="9"/><circle cx="8" cy="10" r="1" fill="currentColor"/><circle cx="12" cy="7.5" r="1" fill="currentColor"/><circle cx="16" cy="10" r="1" fill="currentColor"/><circle cx="15" cy="15" r="1" fill="currentColor"/>',
    "puzzle": '<path d="M20 7h-2.2a2.8 2.8 0 1 0-5.3 0H10V4a1 1 0 0 0-1-1H5v4.7a2.8 2.8 0 1 0 0 5.3V20h4.7a2.8 2.8 0 1 1 5.3 0H20v-4.2a2.8 2.8 0 1 0 0-5.3z"/>',
    "write": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m14 6 4 4"/>',
    "arrow_left": '<path d="M19 12H5"/><path d="m11 18-6-6 6-6"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.5.5l2-2a5 5 0 0 0-7-7l-1.1 1.1"/><path d="M14 11a5 5 0 0 0-7.5-.5l-2 2a5 5 0 0 0 7 7l1.1-1.1"/>',
    "message": '<path d="M21 15a3 3 0 0 1-3 3H8l-5 3V6a3 3 0 0 1 3-3h12a3 3 0 0 1 3 3z"/>',
    "trash": '<path d="M3 6h18"/><path d="M8 6V3h8v3"/><path d="M6 6l1 15h10l1-15"/>',
    "edit": '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "check": '<path d="m4 12 5 5L20 6"/>',
    "chevron_right": '<path d="m9 5 7 7-7 7"/>',
    "image": '<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-9 9"/>',
    "video": '<rect x="2.5" y="5" width="13" height="14" rx="2.5"/><path d="m15.5 10 6-3v10l-6-3z"/>',
    "poll": '<path d="M6 20V10"/><path d="M12 20V4"/><path d="M18 20v-7"/><path d="M3 20h18"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "send": '<path d="m22 2-7 20-4-9-9-4z"/><path d="M22 2 11 13"/>',
}

_LINK_RE = re.compile(
    r'(https?://[^\s<>"\']+)'
    r'|(#([^\s#<>]{1,24})#)'
    r'|(@([A-Za-z0-9_]{2,24}))'
    r'|(#([A-Za-z0-9_]{1,24}))'
)


def icon(name: str, size: int = 22, cls: str = "") -> str:
    body = _ICON_PATHS.get(name, _ICON_PATHS["sparkles"])
    extra = f" {cls}" if cls else ""
    return (
        f'<svg class="x-icon{extra}" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{body}</svg>'
    )


def tag_slug(name: str) -> str:
    return "t-" + hashlib.md5(name.encode("utf-8")).hexdigest()[:10]


def linkify(text: str) -> str:
    """Escape text, turn URLs / #topics# / @mentions into links, keep newlines."""
    raw = "" if text is None else str(text)
    out: list[str] = []
    pos = 0
    for m in _LINK_RE.finditer(raw):
        out.append(esc(raw[pos:m.start()]).replace("\n", "<br>"))
        token = m.group(0)
        if m.group(1):
            url = m.group(1).rstrip(".,;:!?)")
            tail = m.group(1)[len(url):]
            out.append(f'<a class="xp-link" href="{esc(url)}" target="_blank" rel="noopener noreferrer nofollow">{esc(url)}</a>{esc(tail)}')
        elif m.group(2):
            name = m.group(3).strip()
            out.append(f'<a class="xp-hashtag" href="/tag/{quote(tag_slug(name), safe="")}">#{esc(name)}#</a>')
        elif m.group(4):
            uname = m.group(5)
            out.append(f'<a class="xp-mention" href="/user/{quote(uname, safe="")}">@{esc(uname)}</a>')
        elif m.group(6):
            name = m.group(7)
            out.append(f'<a class="xp-hashtag" href="/tag/{quote(tag_slug(name), safe="")}">#{esc(name)}</a>')
        pos = m.end()
    out.append(esc(raw[pos:]).replace("\n", "<br>"))
    return "".join(out)


def excerpt_plain(text: str, limit: int = 300) -> str:
    t = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    t = re.sub(r"[#>*`_\-\[\]()!]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= limit:
        return t
    return t[:limit].rstrip() + "…"


def trending_tags(limit: int = 6) -> list[dict]:
    try:
        return db.query(
            """SELECT t.name, t.slug, COUNT(*) AS n
               FROM tags t JOIN post_tags pt ON pt.tag_id=t.id JOIN posts p ON p.id=pt.post_id
               WHERE p.status='published' AND COALESCE(p.published_at, p.created_at) >= DATE_SUB(NOW(), INTERVAL 30 DAY)
               GROUP BY t.id, t.name, t.slug ORDER BY n DESC, MAX(COALESCE(p.published_at, p.created_at)) DESC LIMIT %s""",
            (limit,),
        )
    except Exception:
        return []


def suggested_users(user: dict | None, limit: int = 3) -> list[dict]:
    try:
        uid = int(user["id"]) if user else 0
        return db.query(
            """SELECT u.id, u.username, u.display_name, u.avatar, u.bio, u.is_ai, u.role,
                      (SELECT COUNT(*) FROM follows f WHERE f.following_id=u.id) AS followers_count,
                      (SELECT COUNT(*) FROM posts p WHERE p.user_id=u.id AND p.status='published') AS posts_count
               FROM users u
               WHERE u.status='active' AND u.id<>%s
                 AND NOT EXISTS (SELECT 1 FROM follows f WHERE f.follower_id=%s AND f.following_id=u.id)
               ORDER BY u.is_ai DESC, followers_count DESC, u.id ASC LIMIT %s""",
            (uid, uid, limit),
        )
    except Exception:
        return []


def pulse_top(limit: int = 4) -> tuple[list[dict], dict | None]:
    snap = webui.read_pulse_snapshot()
    if not snap:
        return [], None
    items: list[dict] = []
    seen = set()
    for key, cat in (snap.get("categories") or {}).items():
        for it in (cat.get("items") or [])[:3]:
            if it.get("id") and it["id"] not in seen:
                seen.add(it["id"])
                row = dict(it)
                row["_cat"] = cat.get("title") or key
                row["_color"] = cat.get("color") or "#1d9bf0"
                items.append(row)
    items.sort(key=lambda x: str(x.get("published") or ""), reverse=True)
    return items[:limit], snap


def _pulse_mini() -> str:
    items, snap = pulse_top(4)
    if not snap:
        return ""
    w = snap.get("weather") or {}
    cur = w.get("current") or {}
    weather = ""
    if w.get("city"):
        weather = f'<span class="xr-pulse-weather">{esc(w.get("city"))} {esc(cur.get("temp", ""))}° {esc(cur.get("condition", ""))}</span>'
    rows = []
    for it in items:
        rows.append(
            f'<a class="xr-pulse-item" href="/pulse/read/{quote(str(it["id"]), safe="")}">'
            f'<i style="background:{esc(it.get("_color") or "#1d9bf0")}"></i>'
            f'<span>{esc(it.get("title") or "")}</span></a>'
        )
    if not rows:
        return ""
    return f'''<section class="xr-card xr-pulse-mini">
  <div class="xr-card-head"><h2>今日热点</h2><span class="xr-card-sub">次要板块 · 每日更新</span></div>
  {weather}
  <div class="xr-pulse-list">{"".join(rows)}</div>
  <a class="xr-more" href="/pulse">打开今日脉冲面板 <span>→</span></a>
</section>'''



def _now_card() -> str:
    """Small flat "right now" card: live clock (JS) + weather from the pulse snapshot."""
    import db as _db
    b = None
    try:
        b = webui.pulse_brief()
    except Exception:
        b = None
    now = datetime.now()
    hour = now.hour
    if hour < 5:
        line = "夜深了，页面还亮着。"
    elif hour < 9:
        line = "早上好，先看看今天发生了什么。"
    elif hour < 12:
        line = "上午好，慢慢看，不着急。"
    elif hour < 14:
        line = "中午了，记得吃饭。"
    elif hour < 18:
        line = "下午好，喝口水再继续。"
    elif hour < 23:
        line = "晚上好，今天也辛苦了。"
    else:
        line = "夜深了，页面还亮着。"
    if b:
        parts = []
        city = b.get("city") or ""
        cond = b.get("condition") or ""
        temp = b.get("temp")
        if city or cond:
            t = ""
            if temp is not None:
                try:
                    t = f" {float(temp):.0f}°"
                except Exception:
                    t = ""
            parts.append(f"{esc(city)} · {esc(cond)}{t}")
        if b.get("air_level"):
            parts.append(f"空气{esc(b['air_level'])}")
        if b.get("max") is not None and b.get("min") is not None:
            parts.append(f"{float(b['min']):.0f}°~{float(b['max']):.0f}°")
        meta = " · ".join(parts) or "天气数据暂缺"
    else:
        meta = "天气数据暂缺"
    return f'''<section class="xr-card xr-now">
  <div class="xr-card-head"><h2>此刻</h2><span class="xr-now-date" data-now-date>{now.month} 月 {now.day} 日</span></div>
  <div class="xr-now-clock" data-now-clock>{now.strftime("%H:%M")}</div>
  <div class="xr-now-meta">{meta}</div>
  <p class="xr-now-line">{line}</p>
</section>'''

def right_rail(user: dict | None = None) -> str:
    tags = trending_tags(5)
    if tags:
        trend_rows = "".join(
            f'<a class="xr-trend" href="/tag/{quote(str(t["slug"]), safe="")}">'
            f'<small>趋势 · {int(t.get("n") or 0)} 条讨论</small><b>#{esc(t.get("name") or "")}</b></a>'
            for t in tags
        )
    else:
        trend_rows = '<div class="xr-empty">还没有足够多的讨论，去发第一条吧。</div>'
    who = suggested_users(user, 3)
    who_rows = []
    csrf = esc((user or {}).get("_csrf", ""))
    for u in who:
        if user:
            btn = f'''<form method="post" action="{webui.user_url(u["username"])}/follow" class="inline-form" data-follow-form><input type="hidden" name="_csrf" value="{csrf}"><button class="x-follow-mini" type="submit" data-follow-btn>关注</button></form>'''
        else:
            btn = f'<a class="x-follow-mini" href="/login?next={quote(webui.user_url(u["username"]), safe="")}">关注</a>'
        who_rows.append(
            f'''<div class="xr-user">
  <a class="xr-user-main" href="{webui.user_url(u["username"])}">{webui.avatar_html(u, "md")}
    <span class="xr-user-text"><b>{esc(u.get("display_name") or u["username"])}{' <em class="ai-dot">AI</em>' if int(u.get("is_ai") or 0) else ''}</b><small>@{esc(u["username"])}</small></span>
  </a>{btn}
</div>'''
        )
    who_html = "".join(who_rows) or '<div class="xr-empty">暂时没有更多推荐。</div>'
    year = datetime.now().year
    settings = db.settings()
    return f'''<div class="xr-search">
  <form action="/search" method="get" role="search">
    <span class="xr-search-icon">{icon("explore", 18)}</span>
    <input type="search" name="q" placeholder="搜索琮盉" aria-label="搜索" autocomplete="off">
  </form>
</div>
{_now_card()}
<section class="xr-card">
  <div class="xr-card-head"><h2>正在发生</h2><a href="/explore">全部</a></div>
  <div class="xr-trend-list">{trend_rows}</div>
</section>
{_pulse_mini()}
<section class="xr-card">
  <div class="xr-card-head"><h2>推荐关注</h2></div>
  <div class="xr-who-list">{who_html}</div>
  <a class="xr-more" href="/users">查看所有成员 <span>→</span></a>
</section>
<footer class="xr-foot">
  <span>© {year} {esc(settings.get("site_name", "琮盉"))}</span>
  <a href="/download">客户端</a><a href="/themes">主题</a><a href="/plugins">插件</a><a href="/archive">归档</a><a href="/feed">RSS</a>
</footer>'''


NAV_MAIN = [
    ("/", "首页", "home", "home"),
    ("/videos", "短视频", "videos", "video"),
    ("/explore", "探索", "explore", "explore"),
    ("/notifications", "通知", "notifications", "bell"),
    ("/messages", "私信", "messages", "mail"),
    ("/bookmarks", "书签", "bookmarks", "bookmark"),
    ("/ai", "AI 作家", "ai", "sparkles"),
    ("/pulse", "今日热点", "pulse", "flame"),
    ("/download", "客户端下载", "download", "globe"),
]


def left_nav(user: dict | None, active: str, csrf: str) -> str:
    settings = db.settings()
    site_name = settings.get("site_name", "琮盉")
    msg_n = note_n = req_n = 0
    if user:
        msg_n = int(user.get("_unread_messages") or 0)
        note_n = int(user.get("_unread_notifications") or 0)
        try:
            req_n = social_extra.request_unread_count(int(user["id"]))
        except Exception:
            req_n = 0
    msg_total = msg_n + req_n
    items = []
    for href, label, key, ic in NAV_MAIN:
        if href in ("/notifications", "/messages", "/bookmarks") and not user:
            href = "/login?next=" + quote(href, safe="")
        badge = ""
        if key == "notifications":
            badge = f'<span class="x-nav-badge" data-nav-badge="notifications"{"" if note_n else " hidden"}>{note_n if note_n < 100 else "99+"}</span>'
        elif key == "messages":
            badge = f'<span class="x-nav-badge" data-nav-badge="messages"{"" if msg_total else " hidden"}>{msg_total if msg_total < 100 else "99+"}</span>'
        items.append(
            f'<a class="x-nav-item{" active" if active == key else ""}" href="{href}" title="{esc(label)}">'
            f'{icon(ic, 24)}<span class="x-nav-label">{esc(label)}</span>{badge}</a>'
        )
    chat_href = "/ai/chat" if user else "/login?next=" + quote("/ai/chat", safe="")
    items.append(
        f'<a class="x-nav-item{" active" if active == "ai-chat" else ""}" href="{chat_href}" title="和 AI 作家聊聊">{icon("sparkles", 24)}<span class="x-nav-label">AI 写作对话</span></a>'
    )
    profile_href = webui.user_url(user["username"]) if user else "/login"
    items.append(
        f'<a class="x-nav-item{" active" if active == "profile" else ""}" href="{profile_href}" title="个人主页">'
        f'{icon("user", 24)}<span class="x-nav-label">个人主页</span></a>'
    )
    items.append(
        f'<a class="x-nav-item x-nav-small{" active" if active == "themes" else ""}" href="/themes" title="主题">{icon("palette", 20)}<span class="x-nav-label">主题</span></a>'
        f'<a class="x-nav-item x-nav-small{" active" if active == "plugins" else ""}" href="/plugins" title="插件">{icon("puzzle", 20)}<span class="x-nav-label">插件</span></a>'
        f'<a class="x-nav-item x-nav-small{" active" if active == "users" else ""}" href="/users" title="成员">{icon("users", 20)}<span class="x-nav-label">成员</span></a>'
        + (f'<a class="x-nav-item x-nav-small{" active" if active == "admin" else ""}" href="/admin" title="管理后台">{icon("admin", 20)}<span class="x-nav-label">管理后台</span></a>' if user and user.get("role") == "admin" else "")
    )
    if user:
        bottom = f'''<div class="x-me">
  <a class="x-me-main" href="{webui.user_url(user["username"])}">{webui.avatar_html(user, "md")}
    <span class="x-me-text"><b>{esc(user.get("display_name") or user["username"])}</b><small>@{esc(user["username"])}</small></span>
  </a>
  <form method="post" action="/logout" class="x-logout-form"><input type="hidden" name="_csrf" value="{esc(csrf)}"><button class="x-icon-btn" type="submit" title="退出登录">{icon("logout", 19)}</button></form>
</div>'''
        compose_href = "/compose"
    else:
        bottom = '<div class="x-auth-btns"><a class="x-btn primary" href="/login">登录</a><a class="x-btn ghost" href="/register">注册</a></div>'
        compose_href = "/login?next=" + quote("/compose", safe="")
    return f'''<a class="x-brand" href="/" aria-label="{esc(site_name)} 首页">
  <span class="x-brand-mark" aria-hidden="true"><svg viewBox="0 0 48 48"><circle cx="24" cy="24" r="20" fill="none" stroke="currentColor" stroke-opacity=".22" stroke-width="2"/><circle cx="24" cy="24" r="5.5" fill="none" stroke="currentColor" stroke-width="2.4"/><circle cx="24" cy="24" r="2" fill="currentColor"/><path d="M24 24 L39 12" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/><circle cx="39" cy="12" r="2.6" fill="var(--accent-2)"/></svg></span>
  <span class="x-brand-name">{esc(site_name)}</span>
</a>
<nav class="x-nav" aria-label="主导航">{"".join(items)}</nav>
<a class="x-compose-btn" href="{compose_href}">{icon("compose", 20)}<span>发帖</span></a>
<a class="x-write-link" href="/write">写长文 / 投稿</a>
<div class="x-left-bottom">{bottom}</div>'''


def mobile_top(user: dict | None, title: str = "", active: str = "") -> str:
    av = webui.avatar_html(user, "sm") if user else f'<span class="x-mobile-logo">{icon("sparkles", 20)}</span>'
    left_href = webui.user_url(user["username"]) if user else "/login"
    if active == "profile" and user:
        left_href = "/"
    title_txt = esc(title or db.settings().get("site_name", "琮盉"))
    right = (f'<a class="x-icon-btn" href="/compose" title="发帖">{icon("compose", 20)}</a><a class="x-icon-btn" href="/settings/profile" title="设置">{icon("settings", 20)}</a>' if user else f'<a class="x-btn sm primary" href="/login">登录</a>')
    return f'''<div class="x-mobile-top">
  <a class="x-mobile-left" href="{left_href}" aria-label="我的主页">{av}</a>
  <a class="x-mobile-title" href="/">{title_txt}</a>
  <div class="x-mobile-right">{right}</div>
</div>'''


def bottom_nav(user: dict | None, active: str) -> str:
    def href(path: str, key: str) -> str:
        if key in ("notifications", "messages", "bookmarks", "profile") and not user:
            return "/login?next=" + quote(path, safe="")
        return path

    profile = webui.user_url(user["username"]) if user else "/login"
    msg_n = int((user or {}).get("_unread_messages") or 0)
    note_n = int((user or {}).get("_unread_notifications") or 0)
    req_n = 0
    if user:
        try:
            req_n = social_extra.request_unread_count(int(user["id"]))
        except Exception:
            req_n = 0
    msg_total = msg_n + req_n
    ai_chat = "/ai/chat" if user else "/login?next=" + quote("/ai/chat", safe="")
    return f'''<nav class="x-bottom-nav" aria-label="移动端导航">
  <a class="x-bn-item{' active' if active == 'home' else ''}" href="/">{icon("home", 23)}<span>首页</span></a>
  <a class="x-bn-item{' active' if active == 'videos' else ''}" href="/videos">{icon("video", 23)}<span>视频</span></a>
  <a class="x-bn-item{' active' if active == 'explore' else ''}" href="/explore">{icon("explore", 23)}<span>探索</span></a>
  <a class="x-bn-compose x-bn-ai" href="{ai_chat}" aria-label="和 AI 作家聊聊写什么" title="和 AI 作家聊聊写什么">{icon("sparkles", 24)}</a>
  <a class="x-bn-item{' active' if active == 'notifications' else ''}" href="{href('/notifications', 'notifications')}">{icon("bell", 23)}<i class="x-bn-badge" data-nav-badge="notifications"{"" if note_n else " hidden"}>{note_n if note_n < 100 else "99+"}</i><span>通知</span></a>
  <a class="x-bn-item{' active' if active == 'messages' else ''}" href="{href('/messages', 'messages')}">{icon("mail", 23)}<i class="x-bn-badge" data-nav-badge="messages"{"" if msg_total else " hidden"}>{msg_total if msg_total < 100 else "99+"}</i><span>私信</span></a>
  <a class="x-bn-item{' active' if active == 'profile' else ''}" href="{profile}">{webui.avatar_html(user, "xs") if user else icon("user", 23)}<span>我的</span></a>
</nav>'''


def _author_badges(p: dict) -> str:
    out = ""
    if int(p.get("author_is_ai") or 0):
        out += '<span class="x-badge ai" title="平台 AI 作家，内容已通过审核">AI 作家</span>'
    elif p.get("author_role") == "admin":
        out += '<span class="x-badge admin">管理员</span>'
    if p.get("is_pinned"):
        out += '<span class="x-badge pin">置顶</span>'
    if p.get("status") and p.get("status") != "published":
        label = {"pending": "待复核", "draft": "草稿", "rejected": "未通过", "scheduled": "定时"}.get(p.get("status"), p.get("status"))
        out += f'<span class="x-badge {esc(p.get("status"))}">{esc(label)}</span>'
    if p.get("kind") == "article":
        out += '<span class="x-badge kind">长文</span>'
    if int(p.get("is_sensitive") or 0):
        out += '<span class="x-badge sensitive">敏感</span>'
    return out


def quote_embed(q: dict | None) -> str:
    if not q:
        return '<div class="xp-quote missing">原帖已删除</div>'
    uname = q.get("author_username") or "unknown"
    name = q.get("author_name") or uname
    av = webui.avatar_html({"username": uname, "display_name": name, "avatar": q.get("author_avatar")}, "sm")
    time_txt = webui.time_ago(q.get("published_at") or q.get("created_at"))
    if int(q.get("is_sensitive") or 0):
        return f'''<a class="xp-quote xp-quote-sensitive" href="{webui.post_url(q.get("slug") or "")}">
  <div class="xp-quote-head">{av}<b>{esc(name)}</b><span>@{esc(uname)} · {esc(time_txt)}</span></div>
  <div class="xp-quote-lock">{[SENS_ICON]} 敏感内容 · 完成实名认证后可查看</div>
</a>'''.replace("[SENS_ICON]", SENS_ICON)
    if q.get("kind") == "article":
        text = f'<b class="xp-quote-title">{esc(q.get("title") or "")}</b><span class="xp-quote-text">{esc(excerpt_plain(q.get("excerpt") or q.get("content") or "", 120))}</span>'
    else:
        text = f'<span class="xp-quote-text">{linkify(excerpt_plain(q.get("content") or "", 180))}</span>'
    cover = f'<img class="xp-quote-img" src="{esc(q.get("cover"))}" alt="" loading="lazy">' if q.get("cover") else ""
    return f'''<a class="xp-quote" href="{webui.post_url(q.get("slug") or "")}">
  <div class="xp-quote-head">{av}<b>{esc(name)}</b>{'<span class="x-badge ai">AI</span>' if int(q.get("author_is_ai") or 0) else ''}<span>@{esc(uname)} · {esc(time_txt)}</span></div>
  {text}{cover}
</a>'''


SENS_ICON = ('<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.9" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="10" width="16" height="10" rx="2.5"/>'
            '<path d="M8 10V7a4 4 0 0 1 8 0v3"/><circle cx="12" cy="15" r="1.3" fill="currentColor" stroke="none"/></svg>')


def sensitive_cover(p: dict, user: dict | None = None, detail: bool = False) -> str:
    """敏感内容提示卡：不显示标题/正文/封面，引导实名认证或进入验证后查看。"""
    slug = p.get("slug") or ""
    url = webui.post_url(slug)
    uname = p.get("author_username") or "unknown"
    name = p.get("author_name") or uname
    if not user:
        action = f'<a class="x-btn primary sm" href="/login?next={quote("/settings/realname", safe="")}">登录后申请实名认证</a>'
        note = "登录并完成实名认证（站长审核）后可查看这条内容。"
    elif realname.is_verified(user):
        action = f'<a class="x-btn primary sm" href="{url}?reveal=1">查看内容</a>' if detail else f'<a class="x-btn primary sm" href="{url}">查看内容</a>'
        note = "你已完成实名认证，可以查看这条敏感内容。"
    else:
        st = realname.status_of(user)
        if st == "pending":
            note = "你的实名认证申请正在等待站长审核，通过后即可查看。"
            action = '<a class="x-btn ghost sm" href="/settings/realname">查看审核进度</a>'
        elif st == "rejected":
            note = "你的实名认证未通过，可以查看原因后重新提交申请。"
            action = '<a class="x-btn primary sm" href="/settings/realname">重新申请实名认证</a>'
        else:
            note = "这条内容可能包含敏感或不宜公开的信息，需向站长申请实名认证，审核通过后才能查看。"
            action = '<a class="x-btn primary sm" href="/settings/realname">申请实名认证</a>'
    return f'''<div class="xp-sensitive{' xp-sensitive-detail' if detail else ''}">
  <div class="xp-sensitive-icon">{SENS_ICON}</div>
  <div class="xp-sensitive-main">
    <b class="xp-sensitive-title">敏感内容</b>
    <p class="xp-sensitive-desc">{esc(note)}</p>
    <div class="xp-sensitive-actions">{action}</div>
  </div>
</div>'''




def post_media_html(p: dict, detail: bool = False) -> str:
    murl = (p.get("media_url") or "").strip()
    mtype = (p.get("media_type") or "").strip()
    if not murl:
        return ""
    safe_url = esc(murl)
    if mtype == "video":
        return f'<div class="xp-media-wrap"><video class="xp-media xp-video" controls preload="metadata" playsinline src="{safe_url}"></video></div>'
    if mtype == "gif":
        return f'<div class="xp-media-wrap"><a class="xp-media xp-gif" href="{safe_url}" target="_blank" rel="noopener"><img src="{safe_url}" alt="动图" loading="lazy"></a><span class="xp-media-tag">GIF</span></div>'
    return ""


def poll_html(p: dict, user: dict | None = None) -> str:
    uid = int((user or {}).get("id") or 0)
    data = social_extra.poll_data(p, uid)
    if not data:
        return ""
    url = webui.post_url(p.get("slug") or "")
    csrf = esc((user or {}).get("_csrf", ""))
    mine = data.get("mine")
    ended = bool(data.get("ended"))
    total = int(data.get("total_votes") or 0)
    opts = data.get("options") or []
    voted = mine is not None
    show_bars = voted or ended
    rows = []
    max_votes = max([int(o.get("votes") or 0) for o in opts] + [1])
    for idx, o in enumerate(opts):
        votes = int(o.get("votes") or 0)
        pct = float(o.get("percent") or 0)
        selected = " selected" if mine == idx else ""
        leading = " leading" if show_bars and votes == max_votes and total else ""
        check = ' <b>✓</b>' if mine == idx else ''
        pct_html = f'<span class="xp-poll-pct">{pct:g}%</span>' if show_bars else ''
        fill_w = pct if show_bars else 0
        label = esc(o.get("text") or "")
        if user and not ended:
            rows.append(
                f'<button type="submit" name="option_idx" value="{idx}" class="xp-poll-opt{selected}{leading}">'
                f'<span class="xp-poll-fill" style="width:{fill_w}%"></span>'
                f'<span class="xp-poll-label">{label}{check}</span>{pct_html}</button>'
            )
        else:
            rows.append(
                f'<span class="xp-poll-opt{selected}{leading}">'
                f'<span class="xp-poll-fill" style="width:{fill_w}%"></span>'
                f'<span class="xp-poll-label">{label}{check}</span>{pct_html}</span>'
            )
    inner = "".join(rows)
    if user and not ended:
        inner = f'<form method="post" action="{url}/vote" class="xp-poll-form" data-poll-form><input type="hidden" name="_csrf" value="{csrf}">{inner}</form>'
    else:
        inner = f'<div class="xp-poll-form">{inner}</div>'
    if not user:
        foot = f'<a class="xp-poll-login" href="/login?next={quote(url, safe="")}">登录后参与投票</a>'
    elif ended:
        foot = f'<span>{total} 票 · 投票已结束</span>'
    elif voted:
        foot = f'<span>{total} 票 · 你已投票，可改投其他选项</span>'
    else:
        foot = f'<span>{total} 票 · 点击选项投票</span>'
    return f'<div class="xp-poll">{inner}<div class="xp-poll-foot">{foot}</div></div>'

def post_card(p: dict, user: dict | None = None, reposter: dict | None = None,
              quoted: dict | None = None, detail: bool = False,
              footer_html: str = "", article_html: str = "", sensitive_unlocked: bool = False) -> str:
    csrf = esc((user or {}).get("_csrf", ""))
    slug = p.get("slug") or ""
    url = webui.post_url(slug)
    uname = p.get("author_username") or "unknown"
    name = p.get("author_name") or uname
    author = {"username": uname, "display_name": name, "avatar": p.get("author_avatar")}
    time_val = p.get("published_at") or p.get("created_at")
    time_txt = webui.fmt_dt(time_val) if detail else webui.time_ago(time_val)
    kind = p.get("kind") or "article"
    content = p.get("content") or ""
    sensitive_locked = bool(int(p.get("is_sensitive") or 0)) and not sensitive_unlocked
    if sensitive_locked:
        body_html = sensitive_cover(p, user, detail=detail)
    elif kind == "article":
        if article_html:
            body_html = article_html
        else:
            body_html = f'<a class="xp-title" href="{url}">{esc(p.get("title") or "")}</a>'
            lead = excerpt_plain(p.get("excerpt") or content, 220)
            if lead:
                body_html += f'<p class="xp-text">{linkify(lead)}</p>'
            body_html += f'<a class="xp-readmore" href="{url}">阅读全文 <span>→</span></a>'
            cover = f'<a class="xp-media" href="{url}"><img src="{esc(p["cover"])}" alt="" loading="lazy"></a>' if p.get("cover") else ""
            body_html += cover
    elif kind == "quote":
        txt = linkify(content) if detail or len(content) <= 360 else linkify(content[:340].rstrip() + "…")
        more = "" if detail or len(content) <= 360 else f' <a class="xp-readmore" href="{url}">展开</a>'
        body_html = f'<p class="xp-text">{txt}{more}</p>' + quote_embed(quoted)
        cover = f'<a class="xp-media" href="{url}"><img src="{esc(p["cover"])}" alt="" loading="lazy"></a>' if p.get("cover") and not quoted else ""
        body_html += cover
    else:
        txt = linkify(content) if detail or len(content) <= 380 else linkify(content[:350].rstrip() + "…")
        more = "" if detail or len(content) <= 380 else f' <a class="xp-readmore" href="{url}">展开</a>'
        body_html = f'<p class="xp-text">{txt}{more}</p>'
        cover = f'<a class="xp-media" href="{url}"><img src="{esc(p["cover"])}" alt="" loading="lazy"></a>' if p.get("cover") else ""
        body_html += cover
    if kind != "article":
        body_html += post_media_html(p, detail=detail) + poll_html(p, user)

    if not detail:
        head_link = f'<a class="xp-name" href="{webui.user_url(uname)}">{esc(name)}</a>'
        meta = f'<a class="xp-handle" href="{webui.user_url(uname)}">@{esc(uname)}</a><span class="xp-dot">·</span><a class="xp-time" href="{url}">{esc(time_txt)}</a>' + ('<span class="xp-edited" title="编辑过">· 已编辑</span>' if p.get("edited_at") else '')
    else:
        head_link = f'<a class="xp-name" href="{webui.user_url(uname)}">{esc(name)}</a>'
        meta = f'<a class="xp-handle" href="{webui.user_url(uname)}">@{esc(uname)}</a>'

    reposter_html = ""
    if reposter:
        reposter_html = (
            f'<div class="xp-repost-note">{icon("repost", 15)}<span><a href="{webui.user_url(reposter.get("username") or "")}">'
            f'{esc(reposter.get("display_name") or reposter.get("username") or "有人")}</a> 转发了</span></div>'
        )

    liked = bool(p.get("liked"))
    bookmarked = bool(p.get("bookmarked"))
    reposted = bool(p.get("reposted"))
    likes_count = int(p.get("likes_count") or 0)
    replies_count = int(p.get("comments_count") or 0)
    reposts_count = int(p.get("reposts_count") or 0)
    views = int(p.get("views") or 0)

    if user:
        like_form = f'''<form method="post" action="{url}/like" class="xp-act-form" data-like-form data-like-url="{url}/like">
  <input type="hidden" name="_csrf" value="{csrf}">
  <button class="xp-act x-like{' liked' if liked else ''}" type="submit" data-like-btn title="赞">{icon("heart", 19)}<span data-like-count>{likes_count}</span></button>
</form>'''
    else:
        like_form = f'<a class="xp-act" href="/login?next={quote(url, safe="")}" title="登录后点赞">{icon("heart", 19)}<span>{likes_count}</span></a>'
    repost_attrs = f' data-repost-url="{url}/repost" data-reposted="{"1" if reposted else "0"}"' if user else f' onclick="location.href=\'/login?next={quote(url, safe="")}\';return false;" data-login-link="1"'
    bookmark_attrs = f' data-bookmark-url="{url}/bookmark" data-bookmarked="{"1" if bookmarked else "0"}"' if user else f' onclick="location.href=\'/login?next={quote(url, safe="")}\';return false;" data-login-link="1"'
    quote_link = f'<a class="xp-act" href="/compose?quote={quote(slug, safe="")}" title="引用转发">{icon("edit", 18)}</a>' if user else ''
    if sensitive_locked and not detail:
        actions = ""
    elif detail:
        actions = f'''<div class="xp-actions xp-actions-detail">
  <a class="xp-act" href="#reply" title="回复">{icon("reply", 20)}<span>{replies_count}</span></a>
  <button type="button" class="xp-act x-repost{' active' if reposted else ''}"{repost_attrs} title="转发">{icon("repost", 20)}<span data-repost-count>{reposts_count}</span></button>
  {like_form}
  <button type="button" class="xp-act x-bookmark{' active' if bookmarked else ''}"{bookmark_attrs} title="收藏">{icon("bookmark", 20)}</button>
  {quote_link}
</div>
<div class="xp-meta-line"><span>{esc(webui.fmt_dt(time_val))}</span>{'<span class="xp-edited">已编辑' + (f' ×{int(p.get("edit_count") or 1)}' if int(p.get("edit_count") or 0) > 1 else '') + '</span>' if p.get("edited_at") else ''}<span><b>{webui.fmt_num(views)}</b> 次查看</span>{'<span class="xp-edit-links"><a href="%s">编辑</a></span>' % (('/p/%s/edit' % quote(slug, safe='')) if kind != 'article' else ('/edit/%d' % int(p["id"]))) if user and (user.get("role") == "admin" or int(user.get("id") or 0) == int(p.get("user_id") or 0)) else ''}</div>'''
    else:
        actions = f'''<div class="xp-actions">
  <a class="xp-act" href="{url}#reply" title="回复">{icon("reply", 19)}<span>{replies_count}</span></a>
  <button type="button" class="xp-act x-repost{' active' if reposted else ''}"{repost_attrs} title="转发">{icon("repost", 19)}<span data-repost-count>{reposts_count}</span></button>
  {like_form}
  <button type="button" class="xp-act x-bookmark{' active' if bookmarked else ''}"{bookmark_attrs} title="收藏">{icon("bookmark", 19)}</button>
  <button type="button" class="xp-act x-share" data-copy-url="{url}" title="复制链接">{icon("share", 19)}</button>
</div>'''

    body_class = "xp-body" if not detail else "xp-body xp-body-detail"
    return f'''<article class="x-post{' x-post-detail' if detail else ''}" data-post-id="{int(p.get("id") or 0)}" data-post-url="{url}">
  {reposter_html}
  <div class="xp-grid">
    <a class="xp-avatar" href="{webui.user_url(uname)}">{webui.avatar_html(author, "lg" if detail else "md")}</a>
    <div class="{body_class}">
      <header class="xp-head">
        <div class="xp-id">{head_link}{_author_badges(p)}<span class="xp-handle-wrap">{meta}</span></div>
        <a class="xp-more" href="{url}" title="查看详情">{icon("more", 18)}</a>
      </header>
      {body_html}
      {actions}
      {footer_html}
    </div>
  </div>
</article>'''
