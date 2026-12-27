#!/usr/bin/env python3
"""X-style white flat UI overrides for 琮盉 secondary pages.

`UIRoutes` sits first in the Handler MRO so GET handlers defined here win over
the older gradient-era templates, while POST handlers stay untouched.
"""
from __future__ import annotations

import math
from urllib.parse import urlencode

import db
import moderation
import media
import social_extra
import social_ui
import webui
from webui import esc, q1, qint

MAX_ATTACHMENTS = 6


def _x_head(title: str, subtitle: str = "", back: str = "", action: str = "", tabs: str = "") -> str:
    back_html = (
        f'<a class="x-ph-back" href="{esc(back)}" aria-label="返回">{social_ui.icon("arrow_left", 20)}</a>'
        if back else ""
    )
    sub_html = f'<p class="x-page-desc">{subtitle}</p>' if subtitle else ""
    tabs_html = f'<div class="x-tabs">{tabs}</div>' if tabs else ""
    return (
        f'<header class="x-page-head x-page-head-sub">'
        f'<div class="x-ph-row">{back_html}<h1>{esc(title)}</h1>'
        f'{f"<span class=x-ph-action-group>{action}</span>" if action else ""}</div>'
        f'{sub_html}{tabs_html}</header>'
    )


def _x_pager(page: int, total_pages: int, base: str, params: dict | None = None) -> str:
    if total_pages <= 1:
        return ""
    query = {k: v for k, v in (params or {}).items() if v not in (None, "")}

    def link(p: int) -> str:
        q = dict(query)
        q["page"] = p
        return base + "?" + urlencode(q)

    out = ['<nav class="x-pager" aria-label="分页">']
    if page > 1:
        out.append(f'<a class="x-pager-btn" href="{esc(link(page - 1))}">上一页</a>')
    else:
        out.append('<span class="x-pager-btn disabled">上一页</span>')
    out.append(f'<span class="x-pager-info">{page} / {total_pages}</span>')
    if page < total_pages:
        out.append(f'<a class="x-pager-btn" href="{esc(link(page + 1))}">下一页</a>')
    else:
        out.append('<span class="x-pager-btn disabled">下一页</span>')
    out.append("</nav>")
    return "".join(out)


def _pill(text: str, tone: str = "") -> str:
    return f'<span class="x-pill {tone}">{esc(text)}</span>'


def _post_list_compact(rows: list[dict], empty_title: str, empty_text: str) -> str:
    if not rows:
        return f'<div class="x-empty"><h3>{esc(empty_title)}</h3><p>{esc(empty_text)}</p></div>'
    out = []
    for p in rows:
        out.append(f'''<article class="x-row x-post-row">
  <a class="x-row-main" href="{webui.post_url(p["slug"])}">
    <div class="x-row-title">{esc(p["title"])}</div>
    <div class="x-row-sub">{esc(p.get("excerpt") or "")[:150]}</div>
    <div class="x-row-meta">
      {webui.avatar_html({"username": p.get("author_username"), "display_name": p.get("author_name"), "avatar": p.get("author_avatar")}, "xs")}
      <span>{esc(p.get("author_name") or p.get("author_username") or "")}</span>
      <span class="dot">·</span><span>{esc(webui.time_ago(p.get("published_at") or p.get("created_at")))}</span>
      {f'<span class="dot">·</span><span>{esc(p.get("category_name"))}</span>' if p.get("category_name") else ""}
      <span class="dot">·</span><span>赞 {int(p.get("likes_count") or 0)}</span>
      <span class="dot">·</span><span>评 {int(p.get("comments_count") or 0)}</span>
    </div>
  </a>
  <span class="x-row-arrow">{social_ui.icon("chevron_right", 18)}</span>
</article>''')
    return "".join(out)


class UIRoutes:
    # ------------------------------------------------------------------ helpers
    def _x_render(self, title: str, body: str, active: str = "", rail: bool = True, hide_rail: bool = False,
                  status: int = 200, main_class: str = "") -> None:
        html = webui.layout(
            title=title, body=body, user=self.user, query=self.query if status == 200 else None,
            active=active, rail=rail, hide_rail=hide_rail, main_class=main_class,
        )
        self._html(html, status)

    # ------------------------------------------------------------------ messages
    def _get_messages(self):
        if not self.user:
            return self._redirect("/login", next="/messages")
        uid = int(self.user["id"])
        q = q1(self.query, "q").strip()[:40]
        tab = q1(self.query, "tab", "inbox")
        if tab not in ("inbox", "requests"):
            tab = "inbox"
        csrf = esc(self.user["_csrf"])
        search_form = f'''<div class="x-inline-search">
  <form method="get" action="/messages" class="x-search-box">
    <span class="x-search-ico">{social_ui.icon("explore", 18)}</span>
    <input type="search" name="q" value="{esc(q)}" placeholder="搜索成员，开始一段新对话" autocomplete="off">
    <button type="submit" class="x-search-go">找人</button>
  </form>
</div>'''
        if q:
            rows = db.query(
                """SELECT u.id, u.username, u.display_name, u.avatar, u.bio, u.role
                   FROM users u WHERE u.status='active' AND u.id<>%s
                     AND (u.username LIKE %s OR u.display_name LIKE %s OR u.bio LIKE %s)
                   ORDER BY u.id ASC LIMIT 30""",
                (uid, f"%{q}%", f"%{q}%", f"%{q}%"),
            )
            items = []
            for u in rows:
                items.append(f'''<a class="x-dm-row" href="/messages/{esc(u["username"])}">
  {webui.avatar_html(u, "md")}
  <div class="x-dm-main">
    <div class="x-dm-top"><b>{esc(u.get("display_name") or u["username"])}</b><span class="x-dm-handle">@{esc(u["username"])}</span></div>
    <div class="x-dm-preview">{esc((u.get("bio") or "还没有写简介").strip()[:90])}</div>
  </div>
  <span class="x-btn ghost sm">发私信</span>
</a>''')
            if not items:
                items.append(f'<div class="x-empty"><h3>没有找到「{esc(q)}」</h3><p>换个关键词，或者去成员页逛逛。</p></div>')
            body = (
                _x_head("私信", "搜索结果会直接打开与对方的对话。", back="/messages",
                        action=f'<a class="x-ph-action" href="/users" title="全部成员">{social_ui.icon("users", 20)}</a>')
                + search_form
                + f'<div class="x-dm-list">{"".join(items)}</div>'
            )
            return self._x_render("私信", body, active="messages")

        convs = db.query(
            "SELECT * FROM conversations WHERE user_a=%s OR user_b=%s ORDER BY last_message_at DESC, id DESC LIMIT 150",
            (uid, uid),
        )
        inbox_items, request_items = [], []
        for c in convs:
            status = c.get("conv_status") or "inbox"
            if status == "declined":
                continue
            oid = int(c["user_b"]) if int(c["user_a"]) == uid else int(c["user_a"])
            other = db.one("SELECT id, username, display_name, avatar, bio, role FROM users WHERE id=%s", (oid,))
            if not other:
                continue
            if social_extra.has_blocked(uid, oid):
                continue
            last = db.one("SELECT * FROM messages WHERE conversation_id=%s ORDER BY id DESC LIMIT 1", (c["id"],))
            unread = int(db.scalar("SELECT COUNT(*) FROM messages WHERE conversation_id=%s AND recipient_id=%s AND read_at IS NULL", (c["id"], uid)))
            preview = social_extra.message_preview(last)
            if last and int(last["sender_id"]) == uid:
                preview = "你：" + preview
            if status == "request" and int(c.get("request_by") or 0) != uid:
                preview = "消息请求 · " + (preview or "对方想和你聊聊")
                request_items.append(f'''<div class="x-dm-row x-dm-request">
  <a class="x-dm-link" href="/messages/{esc(other['username'])}">
    {webui.avatar_html(other, "md")}
    <div class="x-dm-main">
      <div class="x-dm-top"><b>{esc(other.get("display_name") or other["username"])}</b><span class="x-dm-handle">@{esc(other["username"])}</span></div>
      <div class="x-dm-preview">{esc(preview or "对方想和你聊聊")}</div>
    </div>
  </a>
  <div class="x-dm-request-acts">
    <form method="post" action="/messages/{esc(other['username'])}/accept" class="inline-form" data-request-form><input type="hidden" name="_csrf" value="{csrf}"><button class="x-btn primary sm" type="submit">接受</button></form>
    <form method="post" action="/messages/{esc(other['username'])}/reject" class="inline-form" data-request-form><input type="hidden" name="_csrf" value="{csrf}"><button class="x-btn ghost sm" type="submit">忽略</button></form>
  </div>
</div>''')
                continue
            when = webui.time_ago(last.get("created_at") if last else c.get("last_message_at"))
            waiting = '<span class="x-dm-tag">请求已发送</span>' if status == "request" else ""
            inbox_items.append(f'''<a class="x-dm-row{' unread' if unread else ''}" href="/messages/{esc(other['username'])}">
  {webui.avatar_html(other, "md")}
  <div class="x-dm-main">
    <div class="x-dm-top"><b>{esc(other.get("display_name") or other["username"])}</b>{'<span class="ai-dot">AI</span>' if other.get("role") == "ai" else ''}{waiting}<span class="x-dm-handle">@{esc(other["username"])}</span><span class="x-dm-time">{esc(when)}</span></div>
    <div class="x-dm-preview">{esc(preview)}</div>
  </div>
  {f'<span class="x-dm-unread">{unread if unread < 100 else "99+"}</span>' if (unread and status == "inbox") else ""}
</a>''')
        req_count_html = f'<span class="x-tab-count">{len(request_items)}</span>' if request_items else ''
        tabs_html = (
            f'<div class="x-tabs x-home-tabs">'
            f'<a class="x-tab{" active" if tab == "inbox" else ""}" href="/messages">收件箱</a>'
            f'<a class="x-tab{" active" if tab == "requests" else ""}" href="/messages?tab=requests">消息请求 {req_count_html}</a>'
            f'</div>'
        )
        if tab == "requests":
            if not request_items:
                request_items.append(f'''<div class="x-empty"><div class="x-empty-mark">{social_ui.icon("mail", 28)}</div><h3>没有新的消息请求</h3><p>陌生人发来的第一条私信会先进入这里，接受后才会进入收件箱。</p><a class="x-btn primary" href="/messages">回收件箱</a></div>''')
            listing = "".join(request_items)
            subtitle = "陌生人发来的私信会先进入请求箱，接受后才能在收件箱里正常聊天。"
        else:
            if not inbox_items:
                inbox_items.append(f'''<div class="x-empty"><div class="x-empty-mark">{social_ui.icon("mail", 28)}</div><h3>收件箱还很安静</h3><p>在上面搜一个人，或者去成员页点开对方主页，就能发第一条私信。</p><a class="x-btn primary" href="/users">去成员页</a></div>''')
            listing = "".join(inbox_items)
            subtitle = "只有对话双方能看到内容。支持发图片、动图和视频；陌生人发来的消息会先进入「消息请求」。"
        body = (
            _x_head("私信", subtitle, back="",
                    action=f'<a class="x-ph-action" href="/users" title="全部成员">{social_ui.icon("users", 20)}</a>')
            + tabs_html
            + search_form
            + f'<div class="x-dm-list" data-dm-list>{listing}</div>'
        )
        self._x_render("私信", body, active="messages")

    def _get_conversation(self, username: str):
        if not self.user:
            return self._redirect("/login", next=self.path_dec)
        other = db.one("SELECT id, username, display_name, avatar, bio, role, status FROM users WHERE username=%s", (username,))
        if not other:
            return self._not_found("没有找到这位成员。")
        uid, oid = int(self.user["id"]), int(other["id"])
        if uid == oid:
            return self._redirect("/messages", err="不能给自己发私信")
        if social_extra.is_blocked_between(uid, oid):
            return self._error(403, "无法私信", "你们之间存在拉黑关系，解除拉黑后才能发私信。")
        conv = social_extra.find_conversation(uid, oid)
        msgs = []
        request_banner = ""
        composer_html = ""
        if conv:
            msgs = db.query("SELECT * FROM messages WHERE conversation_id=%s ORDER BY id ASC LIMIT 300", (conv["id"],))
            status = conv.get("conv_status") or "inbox"
            is_incoming_request = status == "request" and int(conv.get("request_by") or 0) != uid
            if status == "request" and int(conv.get("request_by") or 0) == uid:
                request_banner = '<div class="x-chat-banner info">你发送了一条消息请求，对方接受后才能进入正常对话。</div>'
            elif status == "declined":
                if int(conv.get("request_by") or 0) == uid:
                    request_banner = '<div class="x-chat-banner err">对方已忽略你的消息请求，暂时无法继续发送消息。</div>'
            elif is_incoming_request:
                request_banner = f'''<div class="x-chat-banner request">
  <div><b>消息请求</b><span>对方还没被你关注。接受后对话会进入收件箱，你们可以正常聊天。</span></div>
  <div class="x-chat-banner-acts">
    <form method="post" action="/messages/{esc(other['username'])}/accept" class="inline-form"><input type="hidden" name="_csrf" value="{esc(self.user['_csrf'])}"><button class="x-btn primary sm" type="submit">接受</button></form>
    <form method="post" action="/messages/{esc(other['username'])}/reject" class="inline-form"><input type="hidden" name="_csrf" value="{esc(self.user['_csrf'])}"><button class="x-btn ghost sm" type="submit">忽略请求</button></form>
  </div>
</div>'''
            if not is_incoming_request and status != "declined":
                db.execute("UPDATE messages SET read_at=NOW() WHERE conversation_id=%s AND recipient_id=%s AND read_at IS NULL", (conv["id"], uid))
                self._refresh_user()
        bubbles = []
        last_day = ""
        for m in msgs:
            mine = int(m["sender_id"]) == uid
            day = webui.fmt_dt(m.get("created_at"), "%Y-%m-%d")
            if day != last_day:
                bubbles.append(f'<div class="x-chat-day"><span>{esc(day)}</span></div>')
                last_day = day
            mt = m.get("media_type") or ""
            mu = m.get("media_url") or ""
            media_html = ""
            if mu:
                safe_mu = esc(mu)
                if mt == "video":
                    media_html = f'<video class="x-chat-media" controls preload="metadata" playsinline src="{safe_mu}"></video>'
                else:
                    media_html = f'<a href="{safe_mu}" target="_blank" rel="noopener" class="x-chat-media-link"><img class="x-chat-media" src="{safe_mu}" alt="{esc(m.get("media_name") or "图片")}"></a>'
            text_html = f'<div class="x-chat-text">{esc(m.get("content") or "").replace(chr(10), "<br>")}</div>' if (m.get("content") or "").strip() else ""
            bubbles.append(f'''<div class="x-chat-row{' mine' if mine else ''}" data-msg-id="{int(m["id"])}">
  {'' if mine else f'<span class="x-chat-avatar">{webui.avatar_html(other, "xs")}</span>'}
  <div class="x-chat-bubble{' has-media' if mu else ''}">{media_html}{text_html}<span class="x-chat-time">{esc(webui.fmt_dt(m.get("created_at"), "%H:%M"))}</span></div>
</div>''')
        if not bubbles:
            bubbles.append(f'<div class="x-chat-empty"><div class="x-chat-empty-avatar">{webui.avatar_html(other, "lg")}</div><b>{esc(other.get("display_name") or other["username"])}</b><p>还没有消息，先打个招呼吧。可以发文字、图片、动图或短视频。</p></div>')
        csrf = esc(self.user["_csrf"])
        other_name = other.get("display_name") or other["username"]
        status = (conv or {}).get("conv_status") or "inbox"
        can_send = not (status == "request" and int((conv or {}).get("request_by") or 0) != uid) and status != "declined"
        if can_send:
            composer_html = f'''<form class="x-chat-form" method="post" action="/messages/{esc(other['username'])}" enctype="multipart/form-data" id="chatForm">
  <input type="hidden" name="_csrf" value="{csrf}">
  <label class="x-chat-attach" title="发送图片 / GIF / 视频（≤25MB）">{social_ui.icon("image", 20)}<input type="file" name="media" accept=".png,.jpg,.jpeg,.webp,.gif,.mp4,.webm,image/*,video/mp4,video/webm" hidden onchange="this.parentNode.querySelector('em').textContent = this.files[0] ? this.files[0].name.slice(0,18) : ''"><em></em></label>
  <textarea id="chatInput" name="content" rows="1" maxlength="1000" placeholder="发消息给 {esc(other_name)}…"></textarea>
  <button class="x-chat-send" type="submit" title="发送">{social_ui.icon("send", 18)}<span>发送</span></button>
</form>'''
        head = f'''<header class="x-chat-head">
  <a class="x-ph-back" href="/messages" aria-label="返回私信">{social_ui.icon("arrow_left", 20)}</a>
  <a class="x-chat-peer" href="{webui.user_url(other['username'])}">
    {webui.avatar_html(other, "xs")}
    <span class="x-chat-peer-main"><b>{esc(other_name)}</b><small>@{esc(other["username"])}</small></span>
  </a>
  <a class="x-ph-action" href="{webui.user_url(other['username'])}" title="查看主页">{social_ui.icon("user", 20)}</a>
</header>'''
        body = f'''<div class="x-page-head" hidden></div><div class="x-chat-shell">{head}{request_banner}<div class="x-chat-body" id="chatWindow" data-peer="{esc(other['username'])}">{"".join(bubbles)}</div>{composer_html}</div>'''
        self._x_render(f"与 {other_name} 的私信", body, active="messages", rail=False, hide_rail=True, main_class="x-chat-page")

    # ------------------------------------------------------------------ settings
    # ------------------------------------------------------------------ settings
    def _render_settings(self, err: str = "", ok: str = ""):
        u = self.user
        flash = ""
        if err:
            flash += f'<div class="flash err" role="alert"><span>!</span><div>{esc(err)}</div></div>'
        if ok:
            flash += f'<div class="flash ok" role="status"><span>✓</span><div>{esc(ok)}</div></div>'
        csrf = esc(u["_csrf"])
        uid = int(u["id"])
        blocked_users = db.query("SELECT u.id,u.username,u.display_name,u.avatar FROM blocks b JOIN users u ON u.id=b.blocked_id WHERE b.blocker_id=%s ORDER BY b.created_at DESC", (uid,))
        muted_users = db.query("SELECT u.id,u.username,u.display_name,u.avatar FROM mutes m JOIN users u ON u.id=m.muted_id WHERE m.muter_id=%s ORDER BY m.created_at DESC", (uid,))
        words = social_extra.muted_words(uid)
        blocked_chips = "".join(
            f'''<span class="x-rel-chip">{webui.avatar_html(x, "xs")}<a href="{webui.user_url(x['username'])}">{esc(x.get('display_name') or x['username'])}</a><form method="post" action="{webui.user_url(x['username'])}/block" class="inline-form"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="next" value="/settings/profile#privacy"><button class="x-chip-x" type="submit" title="解除拉黑">解除</button></form></span>'''
            for x in blocked_users
        ) or '<span class="x-muted">还没有拉黑任何人。</span>'
        muted_chips = "".join(
            f'''<span class="x-rel-chip">{webui.avatar_html(x, "xs")}<a href="{webui.user_url(x['username'])}">{esc(x.get('display_name') or x['username'])}</a><form method="post" action="{webui.user_url(x['username'])}/mute" class="inline-form"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="next" value="/settings/profile#privacy"><button class="x-chip-x" type="submit" title="取消静音">取消</button></form></span>'''
            for x in muted_users
        ) or '<span class="x-muted">还没有静音任何人。</span>'
        word_chips = "".join(
            f'''<form method="post" action="/settings/muted-words/delete" class="x-word-chip"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="word" value="{esc(w)}"><span>{esc(w)}</span><button type="submit" title="移除屏蔽词">×</button></form>'''
            for w in words
        )
        privacy_html = f'''<section class="x-form-sec" id="privacy">
    <h2>屏蔽与静音</h2>
    <p class="x-muted">拉黑会互相看不到帖子并阻止关注/私信；静音只隐藏对方内容，不通知对方；屏蔽词会从你的时间线和搜索里隐藏包含这些词的帖子与评论。</p>
    <div class="x-rel-block"><h3>已拉黑</h3><div class="x-rel-chips">{blocked_chips}</div></div>
    <div class="x-rel-block"><h3>已静音</h3><div class="x-rel-chips">{muted_chips}</div></div>
    <div class="x-rel-block"><h3>屏蔽词</h3>
      <form method="post" action="/settings/muted-words" class="x-inline-add"><input type="hidden" name="_csrf" value="{csrf}"><input class="x-input" type="text" name="word" maxlength="40" placeholder="输入不想看到的词，例如：剧透" required><button class="x-btn primary sm" type="submit">添加屏蔽词</button></form>
      <div class="x-word-chips">{word_chips or '<span class="x-muted">还没有屏蔽词。</span>'}</div>
    </div>
  </section>
'''
        tabs = (
            f'<a class="x-tab" href="#profile">资料</a>'
            f'<a class="x-tab" href="#avatar">头像</a>'
            f'<a class="x-tab" href="#password">密码</a>'
            f'<a class="x-tab" href="#privacy">屏蔽与静音</a>'
            f'<a class="x-tab" href="#account">账号</a>'
        )
        body = f'''{_x_head("编辑个人资料", "改完点保存就生效，资料会立刻出现在你的主页和每条帖子上。", back=f"/user/{esc(u['username'])}", tabs=tabs)}
{flash}
<div class="x-form-flow">
  <section class="x-form-sec" id="profile">
    <h2>基本资料</h2>
    <form method="post" action="/settings/profile" class="x-form">
      <input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="form_type" value="profile">
      <label class="x-field"><span>用户名</span><input class="x-input" type="text" value="{esc(u["username"])}" disabled><small>注册后不可修改</small></label>
      <label class="x-field"><span>显示名</span><input class="x-input" type="text" name="display_name" value="{esc(u["display_name"])}" required maxlength="30"></label>
      <label class="x-field"><span>邮箱</span><input class="x-input" type="email" name="email" value="{esc(u["email"])}" required maxlength="120"><small>用于登录，不会公开展示</small></label>
      <label class="x-field"><span>个人简介</span><textarea class="x-input x-textarea" name="bio" rows="3" maxlength="300" placeholder="介绍一下你自己…">{esc(u.get("bio") or "")}</textarea></label>
      <div class="x-form-actions"><button class="x-btn primary" type="submit">保存资料</button></div>
    </form>
  </section>
  <section class="x-form-sec" id="avatar">
    <h2>头像</h2>
    <div class="x-avatar-row">
      {webui.avatar_html(u, "xl")}
      <div><b>{esc(u["display_name"])}</b><p class="x-muted">支持 PNG / JPG / WEBP / GIF / BMP，最大 8MB。上传后自动裁成 256×256 并压成 JPEG 存在本地。</p></div>
    </div>
    <form method="post" action="/settings/profile" enctype="multipart/form-data" class="x-form">
      <input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="form_type" value="avatar">
      <label class="x-file-pick"><input type="file" name="avatar" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp" required><span>{social_ui.icon("image", 18)} 选择图片</span></label>
      <div class="x-form-actions"><button class="x-btn primary" type="submit">上传并压缩头像</button></div>
    </form>
  </section>
  <section class="x-form-sec" id="password">
    <h2>修改密码</h2>
    <p class="x-muted">需要先验证当前密码。新密码至少 8 位，并且同时包含字母和数字。</p>
    <form method="post" action="/settings/profile" class="x-form">
      <input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="form_type" value="password">
      <label class="x-field"><span>当前密码</span><input class="x-input" type="password" name="current_password" required autocomplete="current-password"></label>
      <label class="x-field"><span>新密码</span><input class="x-input" type="password" name="new_password" required minlength="8" autocomplete="new-password"></label>
      <label class="x-field"><span>确认新密码</span><input class="x-input" type="password" name="confirm_password" required minlength="8" autocomplete="new-password"></label>
      <div class="x-form-actions"><button class="x-btn primary" type="submit">更新密码</button></div>
    </form>
  </section>
  <section class="x-form-sec" id="account">
    <h2>账号信息</h2>
    <dl class="x-kv">
      <div><dt>用户 ID</dt><dd>{int(u["id"])}</dd></div>
      <div><dt>角色</dt><dd>{esc(u["role"])}</dd></div>
      <div><dt>注册时间</dt><dd>{esc(str(u.get("created_at") or "")[:19])}</dd></div>
      <div><dt>上次登录</dt><dd>{esc(str(u.get("last_login_at") or "—")[:19])}</dd></div>
    </dl>
  </section>
  {privacy_html}
</div>'''
        self._x_render("个人设置", body, active="settings")

    # ------------------------------------------------------------------ editor
    def _render_editor(self, post: dict | None = None, form: dict | None = None, err: str = "", status: int = 200):
        if not self.user:
            return self._redirect("/login", next="/write")
        cats = webui.list_categories()
        existing_atts = db.query("SELECT * FROM attachments WHERE post_id=%s ORDER BY id", (post["id"],)) if post else []
        tags_text = self._post_tags_text(int(post["id"])) if post else ""
        f = dict(form or {})
        title = f.get("title", (post or {}).get("title", ""))
        content = f.get("content", (post or {}).get("content", ""))
        excerpt = f.get("excerpt", (post or {}).get("excerpt", ""))
        cat_val = str(f.get("category_id", (post or {}).get("category_id") or ""))
        tags_val = f.get("tags", tags_text)
        allow_val = str(f.get("allow_comments", (post or {}).get("allow_comments", 1)))
        is_edit = post is not None
        is_admin = self.user.get("role") == "admin"
        action_url = f"/edit/{int(post['id'])}" if is_edit else "/write"
        csrf = esc(self.user["_csrf"])
        options = ['<option value="">未分类</option>']
        for c in cats:
            sel = " selected" if str(c["id"]) == cat_val else ""
            options.append(f'<option value="{int(c["id"])}"{sel}>{esc(c["name"])}</option>')
        preview_html = webui.markdown_render(content) if content else '<p class="x-muted preview-placeholder">输入正文后，这里会自动排版预览。</p>'
        att_rows = ""
        for a in existing_atts:
            att_rows += f'''<label class="x-att-row"><input type="checkbox" name="remove_attachment" value="{int(a["id"])}"><span><b>{esc(a["original_name"])}</b> <small>{media.human_size(a.get("size", 0))}</small></span><em>勾选删除</em></label>'''
        existing_att_block = f'<div class="x-existing-atts"><div class="x-label-like">已有附件 <small>勾选后保存会删除</small></div>{att_rows}</div>' if att_rows else ""
        cover_block = ""
        if post and post.get("cover"):
            cover_block = f'<div class="x-current-cover"><img src="{esc(post["cover"])}" alt="当前封面"><label class="x-check"><input type="checkbox" name="remove_cover" value="1"> 移除当前封面</label></div>'
        status_banner = ""
        if post and post.get("status") != "published":
            status_banner = f'''<div class="x-note">当前状态：<b>{esc(webui._status_label(post.get("status")))}</b>{(" · 审核说明：" + esc(post.get("review_note") or "")) if post.get("review_note") else ""}</div>'''
        err_html = f'<div class="flash err" role="alert"><span>!</span><div>{esc(err)}</div></div>' if err else ""
        submit_label = "保存并重新审核" if (is_edit and post and post.get("status") == "published") else "提交审核并发布"
        admin_btn = '<button class="x-btn ghost" type="submit" name="action" value="publish">直接发布</button>' if is_admin else ""
        head_title = "编辑文章" if is_edit else "写长文"
        sub = "支持 Markdown：## 标题、**加粗**、- 列表、代码块、> 引用、表格。提交后先由本地小模型审核，通过后自动发布。"
        body = f'''{_x_head(head_title, sub, back=("/post/" + esc(post["slug"]) if is_edit else "/"), action=f'<a class="x-ph-action" href="/write">{social_ui.icon("write", 20)}</a>')}
{status_banner}{err_html}
<form method="post" action="{action_url}" enctype="multipart/form-data" id="writeForm" class="x-editor">
  <input type="hidden" name="_csrf" value="{csrf}">
  <div class="x-editor-main">
    <input class="x-editor-title" type="text" name="title" id="titleInput" value="{esc(title)}" required minlength="4" maxlength="120" placeholder="文章标题（4–120 字）" autocomplete="off">
    <textarea class="x-editor-body" name="content" id="contentInput" rows="16" required minlength="20" maxlength="60000" placeholder="正文从这里开始…">{esc(content)}</textarea>
    <details class="x-details" open>
      <summary>摘要与选项</summary>
      <label class="x-field"><span>摘要</span><textarea class="x-input x-textarea" name="excerpt" rows="2" maxlength="500" placeholder="可选，留空会自动从正文提取">{esc(excerpt)}</textarea></label>
      <div class="x-form-grid2">
        <label class="x-field"><span>分类</span><select class="x-input" name="category_id">{"".join(options)}</select></label>
        <label class="x-field"><span>标签</span><input class="x-input" type="text" name="tags" value="{esc(tags_val)}" maxlength="200" placeholder="随笔, 生活, 琮盉"><small>逗号或顿号分隔，最多 8 个</small></label>
      </div>
      <div class="x-form-grid2">
        <div class="x-field"><span>封面图</span><label class="x-file-pick sm"><input type="file" name="cover" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp"><span>{social_ui.icon("image", 17)} 选择封面</span></label>{cover_block}</div>
        <div class="x-field"><span>附件</span><label class="x-file-pick sm"><input type="file" name="attachments" multiple><span>{social_ui.icon("publish_attach", 17) if "publish_attach" in social_ui._ICON_PATHS else "＋"} 选择附件（可多选）</span></label><small>PDF / Office / 图片 / 压缩包 / 音视频等，单个 ≤ 32MB，最多 {MAX_ATTACHMENTS} 个</small>{existing_att_block}</div>
      </div>
      <label class="x-check"><input type="hidden" name="allow_comments" value="0"><input type="checkbox" name="allow_comments" value="1"{' checked' if allow_val == '1' else ''}> 允许评论</label>
      <label class="x-check"><input type="hidden" name="sensitive" value="0"><input type="checkbox" name="sensitive" value="1"{' checked' if str(f.get("sensitive", (post or {}).get("is_sensitive", 0))) in ("1", "True", "true", "on") else ''}> 敏感内容（不直接显示标题/正文/封面，仅实名认证通过的用户可查看）</label>
    </details>
    <details class="x-details">
      <summary>排版预览</summary>
      <div class="post-content x-editor-preview" id="previewPane">{preview_html}</div>
    </details>
  </div>
  <div class="x-editor-bar">
    <span class="x-editor-hint">审核模型 {esc(moderation.get_model())} · 通常 1–3 秒 · <span class="x-char-count" id="charCount">{len(content)} 字</span></span>
    <div class="x-editor-btns">
      <button class="x-btn ghost" type="submit" name="action" value="draft">存草稿</button>
      {admin_btn}
      <button class="x-btn primary" type="submit" name="action" value="submit">{submit_label}</button>
    </div>
  </div>
</form>'''
        self._x_render("编辑文章" if is_edit else "写长文", body, active="write", rail=False, hide_rail=True, status=status)

    # ------------------------------------------------------------------ members
    def _get_users(self):
        q = q1(self.query, "q").strip()[:60]
        page = max(1, qint(self.query, "page", 1))
        per = 24
        where = "u.status='active'"
        params: list = []
        if q:
            where += " AND (u.username LIKE %s OR u.display_name LIKE %s OR u.bio LIKE %s)"
            params += [f"%{q}%", f"%{q}%", f"%{q}%"]
        total = int(db.scalar(f"SELECT COUNT(*) FROM users u WHERE {where}", tuple(params)))
        total_pages = max(1, math.ceil(total / per))
        rows = db.query(
            f"""SELECT u.id, u.username, u.display_name, u.bio, u.avatar, u.role, u.created_at,
                       (SELECT COUNT(*) FROM posts p WHERE p.user_id=u.id AND p.status='published') AS posts_count,
                       (SELECT COUNT(*) FROM follows f WHERE f.following_id=u.id) AS followers_count
                FROM users u WHERE {where}
                ORDER BY (u.role='admin') DESC, u.id ASC LIMIT %s OFFSET %s""",
            tuple(params) + (per, (page - 1) * per),
        )
        csrf = esc(self.user["_csrf"]) if self.user else ""
        following_ids = set()
        if self.user:
            following_ids = {int(r["following_id"]) for r in db.query("SELECT following_id FROM follows WHERE follower_id=%s", (self.user["id"],))}
        cards = []
        for r in rows:
            if self.user and int(r["id"]) != int(self.user["id"]):
                if int(r["id"]) in following_ids:
                    act = f'''<form method="post" action="{webui.user_url(r["username"])}/follow" data-follow-form><input type="hidden" name="_csrf" value="{csrf}"><button class="x-btn ghost sm" type="submit" data-follow-btn>已关注</button></form>'''
                else:
                    act = f'''<form method="post" action="{webui.user_url(r["username"])}/follow" data-follow-form><input type="hidden" name="_csrf" value="{csrf}"><button class="x-btn primary sm" type="submit" data-follow-btn>关注</button></form>'''
            elif self.user:
                act = '<a class="x-btn ghost sm" href="/settings/profile">编辑</a>'
            else:
                act = '<a class="x-btn primary sm" href="/login">登录关注</a>'
            cards.append(f'''<article class="x-member-row">
  <a class="x-member-avatar" href="{webui.user_url(r["username"])}">{webui.avatar_html(r, "md")}</a>
  <div class="x-member-main">
    <div class="x-member-top"><a href="{webui.user_url(r["username"])}"><b>{esc(r["display_name"] or r["username"])}</b></a>{'<span class="x-pill dark">管理员</span>' if r["role"] == "admin" else ''}{'<span class="ai-dot">AI</span>' if r["role"] == "ai" else ''}<span class="x-dm-handle">@{esc(r["username"])}</span></div>
    <p class="x-member-bio">{esc(r["bio"] or "还没有写简介。")}</p>
    <div class="x-member-meta"><span><b>{int(r["posts_count"] or 0)}</b> 文章</span><span><b>{int(r["followers_count"] or 0)}</b> 粉丝</span></div>
  </div>
  <div class="x-member-act">{act}</div>
</article>''')
        if not cards:
            cards.append(f'<div class="x-empty"><h3>没有找到成员</h3><p>换一个关键词再试试。</p></div>')
        search = f'''<div class="x-inline-search">
  <form class="x-search-box" method="get" action="/users">
    <span class="x-search-ico">{social_ui.icon("explore", 18)}</span>
    <input type="search" name="q" value="{esc(q)}" placeholder="搜索用户名、昵称或简介">
    <button type="submit" class="x-search-go">搜索</button>
  </form>
</div>'''
        body = _x_head("成员", f"社区里一共有 {total} 位成员。找到感兴趣的人，点进主页就能关注或私信。", back="/explore") + search + f'<div class="x-member-list">{"".join(cards)}</div>' + _x_pager(page, total_pages, "/users", {"q": q})
        self._x_render("成员", body, active="users")

    # ------------------------------------------------------------------ listing pages
    def _x_listing(self, title: str, heading_desc: str, rows: list[dict], page: int, total_pages: int,
                   total: int, base: str, params: dict, empty_title: str = "这里还没有文章",
                   empty_text: str = "写点什么吧。", intro_html: str = "", active: str = "explore"):
        search = f'''<div class="x-inline-search">
  <form class="x-search-box" method="get" action="/search">
    <span class="x-search-ico">{social_ui.icon("explore", 18)}</span>
    <input type="search" name="q" placeholder="搜索文章、话题或会员" value="">
    <button type="submit" class="x-search-go">搜索</button>
  </form>
</div>'''
        body = (
            _x_head(title, heading_desc, back="/explore")
            + intro_html
            + search
            + f'<div class="x-list-count">{total} 篇文章</div>'
            + _post_list_compact(rows, empty_title, empty_text)
            + _x_pager(page, total_pages, base, params)
        )
        self._x_render(title, body, active=active)

    def _get_category(self, slug: str):
        cat = db.one("SELECT * FROM categories WHERE slug=%s", (slug,))
        if not cat:
            return self._not_found("没有找到这个分类。")
        per = 15
        where = "p.status='published' AND p.category_id=%s"
        rows, page, total_pages, total = self._paginate(
            f"SELECT COUNT(*) FROM posts p WHERE {where}", (cat["id"],),
            f"""SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                       c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
                       (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes_count,
                       (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id AND cm.status='approved') AS comments_count
                FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
                WHERE {where} ORDER BY p.is_pinned DESC, p.published_at DESC, p.id DESC""",
            (cat["id"],), per,
        )
        intro = f'''<section class="x-topic-intro"><span class="x-topic-mark" style="background:{esc(cat.get("color") or "#1d9bf0")}"></span><div><h2>{esc(cat["name"])}</h2><p>{esc(cat.get("description") or "这个分类还没有简介。")}</p></div></section>'''
        self._x_listing(f"分类 · {cat['name']}", "这个分类下的全部文章，按时间从新到旧。", rows, page, total_pages, total,
                        webui.category_url(cat["slug"]), {}, "这个分类下还没有文章", "换个分类看看，或者你来写第一篇。", intro)

    def _get_tag(self, slug: str):
        tag = db.one("SELECT * FROM tags WHERE slug=%s", (slug,))
        if not tag:
            return self._not_found("没有找到这个标签。")
        per = 15
        where = "p.status='published' AND pt.tag_id=%s"
        rows, page, total_pages, total = self._paginate(
            f"SELECT COUNT(*) FROM posts p JOIN post_tags pt ON pt.post_id=p.id WHERE {where}", (tag["id"],),
            f"""SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                       c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
                       (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes_count,
                       (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id AND cm.status='approved') AS comments_count
                FROM posts p JOIN users u ON u.id=p.user_id JOIN post_tags pt ON pt.post_id=p.id
                LEFT JOIN categories c ON c.id=p.category_id
                WHERE {where} ORDER BY p.published_at DESC""",
            (tag["id"],), per,
        )
        intro = f'''<section class="x-topic-intro"><span class="x-topic-mark hash">#</span><div><h2>#{esc(tag["name"])}</h2><p>带这个话题的全部文章。</p></div></section>'''
        self._x_listing(f"话题 · #{tag['name']}", "同一个话题下的文章都聚在这里。", rows, page, total_pages, total,
                        webui.tag_url(tag["slug"]), {}, "这个话题下还没有文章", "来发第一条带这个话题的内容吧。", intro)

    def _get_search(self):
        q = q1(self.query, "q").strip()[:80]
        search = f'''<div class="x-inline-search">
  <form class="x-search-box" method="get" action="/search">
    <span class="x-search-ico">{social_ui.icon("explore", 18)}</span>
    <input type="search" name="q" value="{esc(q)}" placeholder="输入关键词，搜标题、摘要和正文" autofocus>
    <button type="submit" class="x-search-go">搜索</button>
  </form>
</div>'''
        if not q:
            body = _x_head("搜索", "输入关键词，搜遍站内所有文章。", back="/explore") + search + f'''<div class="x-empty"><div class="x-empty-mark">{social_ui.icon("explore", 28)}</div><h3>想找点什么？</h3><p>搜标题、摘要或正文里的任何词都可以。</p></div>'''
            return self._x_render("搜索", body, active="explore")
        per = 15
        where = "p.status='published' AND (p.title LIKE %s OR p.excerpt LIKE %s OR p.content LIKE %s)"
        pat = f"%{q}%"
        rows, page, total_pages, total = self._paginate(
            f"SELECT COUNT(*) FROM posts p WHERE {where}", (pat, pat, pat),
            f"""SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                       c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
                       (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes_count,
                       (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id AND cm.status='approved') AS comments_count
                FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
                WHERE {where} ORDER BY (p.title LIKE %s) DESC, p.published_at DESC""",
            (pat, pat, pat, pat), per,
        )
        tags = db.query("SELECT t.name, t.slug, COUNT(pt.post_id) AS c FROM tags t JOIN post_tags pt ON pt.tag_id=t.id GROUP BY t.id HAVING c>0 ORDER BY c DESC LIMIT 12")
        tag_html = ""
        if tags and not rows:
            tag_html = '<div class="x-chip-row">' + "".join(f'<a class="x-chip" href="{webui.tag_url(t["slug"])}">#{esc(t["name"])}</a>' for t in tags) + "</div>"
        body = (
            _x_head("搜索", f"关键词「{q}」共找到 {total} 篇文章。", back="/explore")
            + search
            + tag_html
            + _post_list_compact(rows, f"没有找到和「{q}」相关的文章", "换个短一点的词，或者去探索页看看热门话题。")
            + _x_pager(page, total_pages, "/search", {"q": q})
        )
        self._x_render(f"搜索：{q}", body, active="explore")

    def _get_archive(self):
        rows = db.query(
            """SELECT p.id, p.title, p.slug, p.published_at, c.name AS category_name, c.slug AS category_slug,
                      u.display_name AS author_name, u.username AS author_username
               FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
               WHERE p.status='published' ORDER BY COALESCE(p.published_at, p.created_at) DESC, p.id DESC LIMIT 600"""
        )
        groups: dict[str, list] = {}
        for r in rows:
            key = str(r.get("published_at") or "")[:7] or "未知时间"
            groups.setdefault(key, []).append(r)
        sections = []
        for month, items in groups.items():
            try:
                year, mon = month.split("-")[:2]
                label = f"{year} 年 {int(mon)} 月"
            except Exception:
                label = month
            lines = []
            for r in items:
                day = str(r.get("published_at") or "")[8:10] or "··"
                lines.append(f'''<a class="x-archive-row" href="{webui.post_url(r["slug"])}">
  <span class="x-archive-day">{esc(day)}</span>
  <span class="x-archive-main"><b>{esc(r["title"])}</b><small>{esc(r.get("author_name") or r.get("author_username") or "")}{(" · " + esc(r["category_name"])) if r.get("category_name") else ""}</small></span>
</a>''')
            sections.append(f'<section class="x-archive-month"><h2>{esc(label)}<small>{len(items)} 篇</small></h2>{"".join(lines)}</section>')
        if not sections:
            sections.append('<div class="x-empty"><h3>归档还是空的</h3><p>发布第一篇文章后，时间线就从这里开始。</p></div>')
        body = _x_head("文章归档", f"按月份排好的时间线，一共 {len(rows)} 篇文章。", back="/explore") + "".join(sections)
        self._x_render("归档", body, active="explore", rail=False)