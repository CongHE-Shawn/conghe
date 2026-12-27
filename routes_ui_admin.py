#!/usr/bin/env python3
"""X-style white flat admin pages (same actions and fields as routes_admin)."""
from __future__ import annotations

import math
import re
import sys

import db
import media
import moderation
import moderation_flow
import realname
import social_ui
import webui
from webui import esc, q1, qint
from routes_ui import _x_head, _x_pager, _pill

ADMIN_LINKS = [
    ("/admin", "概览", "dashboard"),
    ("/admin/posts", "文章", "posts"),
    ("/admin/comments", "评论", "comments"),
    ("/admin/users", "成员", "users"),
    ("/admin/realname", "实名", "realname"),
    ("/admin/categories", "分类", "categories"),
    ("/admin/settings", "设置", "settings"),
]


def _admin_subnav(active: str) -> str:
    links = "".join(
        f'<a class="x-subnav-item{" active" if key == active else ""}" href="{url}">{label}</a>'
        for url, label, key in ADMIN_LINKS
    )
    links += '<a class="x-subnav-item side" href="/" target="_blank">看前台</a>'
    return f'<nav class="x-subnav" aria-label="管理后台导航">{links}</nav>'


def _status_pill(status: str) -> str:
    tone = {"published": "green", "approved": "green", "pending": "amber", "draft": "", "rejected": "red", "active": "green", "banned": "red"}.get(status, "")
    return _pill(webui._status_label(status) if status in ("published", "pending", "draft", "rejected") else ("正常" if status == "active" else ("已封禁" if status == "banned" else webui._status_label(status))), tone)


class UIAdminRoutes:
    def _get_admin(self):
        if not self._admin_guard():
            return
        s = webui.site_stats()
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
            "likes": int(s["likes"]),
            "themes": int(db.scalar("SELECT COUNT(*) FROM themes")),
            "plugins": int(db.scalar("SELECT COUNT(*) FROM plugins")),
            "plugins_on": int(db.scalar("SELECT COUNT(*) FROM plugins WHERE enabled=1")),
            "attachments": int(db.scalar("SELECT COUNT(*) FROM attachments")),
            "messages_unread": int(db.scalar("SELECT COUNT(*) FROM messages WHERE read_at IS NULL")),
        }
        pending_posts = db.query(
            """SELECT p.id, p.title, p.slug, p.status, p.review_note, p.created_at, p.updated_at, u.username AS author_username, u.display_name AS author_name, u.avatar AS author_avatar
               FROM posts p JOIN users u ON u.id=p.user_id WHERE p.status='pending' ORDER BY p.updated_at DESC LIMIT 6"""
        )
        latest_users = db.query("SELECT id, username, display_name, avatar, role, created_at FROM users ORDER BY id DESC LIMIT 6")
        pending_comments = db.query(
            """SELECT cm.id, cm.content, cm.created_at, cm.post_id, cm.review_note, u.username AS author_username, u.display_name AS author_name, u.avatar AS author_avatar,
                      p.title AS post_title, p.slug AS post_slug
               FROM comments cm JOIN users u ON u.id=cm.user_id JOIN posts p ON p.id=cm.post_id
               WHERE cm.status='pending' ORDER BY cm.created_at DESC LIMIT 5"""
        )
        csrf = esc(self.user["_csrf"])
        stats_html = "".join([
            f'<a class="x-stat" href="/admin/posts?status=published"><b>{stats["published"]}</b><span>已发布</span><small>共 {stats["posts"]} 篇</small></a>',
            f'<a class="x-stat" href="/admin/posts?status=pending"><b>{stats["pending"]}</b><span>待审核文章</span><small>草稿 {stats["draft"]} · 未通过 {stats["rejected"]}</small></a>',
            f'<a class="x-stat" href="/admin/comments?status=pending"><b>{stats["comments_pending"]}</b><span>待复核评论</span><small>共 {stats["comments"]} 条</small></a>',
            f'<a class="x-stat" href="/admin/users"><b>{stats["active_users"]}</b><span>正常成员</span><small>共 {stats["users"]} 个账号</small></a>',
            f'<a class="x-stat" href="/themes"><b>{stats["themes"]}</b><span>已装主题</span><small>全站 {esc(db.setting("active_theme", "clean"))}</small></a>',
            f'<a class="x-stat" href="/plugins"><b>{stats["plugins_on"]}/{stats["plugins"]}</b><span>插件运行中</span><small>附件 {stats["attachments"]} 个</small></a>',
        ])
        pp_rows = "".join(f'''<a class="x-row" href="/edit/{int(p["id"])}">
  <div class="x-row-main"><div class="x-row-title">{esc(p["title"])}</div>
  <div class="x-row-meta">{webui.avatar_html({"username": p["author_username"], "display_name": p["author_name"], "avatar": p.get("author_avatar")}, "xs")}<span>{esc(p.get("author_name") or p["author_username"])}</span><span class="dot">·</span><span>{esc(webui.time_ago(p.get("updated_at") or p.get("created_at")))}</span><span class="dot">·</span><span>{esc(p.get("review_note") or "等待复核")}</span></div></div>
  {_pill("待复核", "amber")}
</a>''' for p in pending_posts) or '<div class="x-admin-empty">没有待审核的文章。</div>'
        pc_rows = "".join(f'''<div class="x-row">
  <div class="x-row-main"><div class="x-row-title x-admin-comment">{esc(str(c["content"])[:90])}</div>
  <div class="x-row-meta"><span>{esc(c.get("author_name") or c["author_username"])}</span><span class="dot">·</span><span>评论了《{esc(c.get("post_title") or "")}》</span></div>
  <div class="x-row-meta"><span>{esc(c.get("review_note") or "")}</span></div>
  <div class="x-admin-inline-actions">
    <form method="post" action="/admin/comments/{int(c["id"])}/approve"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="/admin"><button class="x-btn primary sm" type="submit">通过</button></form>
    <form method="post" action="/admin/comments/{int(c["id"])}/reject"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="/admin"><button class="x-btn ghost sm" type="submit">驳回</button></form>
  </div></div>
</div>''' for c in pending_comments) or '<div class="x-admin-empty">没有待复核的评论。</div>'
        u_rows = "".join(f'''<a class="x-row" href="{webui.user_url(u["username"])}">
  {webui.avatar_html(u, "sm")}
  <div class="x-row-main"><div class="x-row-title">{esc(u.get("display_name") or u["username"])} <span class="x-dm-handle">@{esc(u["username"])}</span></div>
  <div class="x-row-meta"><span>{esc(str(u.get("created_at") or "")[:10])} 加入</span></div></div>
  {_pill("管理员", "dark") if u.get("role") == "admin" else _pill("成员")}
</a>''' for u in latest_users)
        b = webui.pulse_brief()
        pulse_txt = f"{b['date_cn']} · {b['articles']} 篇情报 · {b['source_ok']}/{b['source_total']} 信源在线" if b else "快照尚未生成"
        body = (
            _x_head("管理后台", f"欢迎回来，{self.user.get('display_name') or self.user['username']}。审核内容、管理成员与分类、调整站点设置。", back="/",
                    action=f'<a class="x-btn primary sm" href="/write">写文章</a>')
            + _admin_subnav("dashboard")
            + f'<div class="x-stat-grid">{stats_html}</div>'
            + f'<section class="x-admin-sec"><h2>待审核文章{_pill(str(stats["pending"]), "amber") if stats["pending"] else ""}<a class="x-mini-link" href="/admin/posts?status=pending">全部</a></h2>{pp_rows}</section>'
            + f'<section class="x-admin-sec"><h2>待复核评论{_pill(str(stats["comments_pending"]), "amber") if stats["comments_pending"] else ""}<a class="x-mini-link" href="/admin/comments?status=pending">全部</a></h2>{pc_rows}</section>'
            + f'<section class="x-admin-sec"><h2>最新成员<a class="x-mini-link" href="/admin/users">管理</a></h2>{u_rows}</section>'
            + f'<section class="x-admin-sec"><h2>今日热点<a class="x-mini-link" href="/pulse">打开</a></h2><div class="x-admin-pulse"><b>{esc(pulse_txt)}</b><p>{esc(b["headline"]) if b else "今日热点尚未生成快照。"}</p><small>审核模型 {esc(db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b"))} · 未读私信 {stats["messages_unread"]}</small></div></section>'
        )
        self._x_render("管理后台", body, active="admin", rail=False, main_class="x-admin-page")

    def _get_admin_posts(self):
        if not self._admin_guard():
            return
        status = q1(self.query, "status", "all")
        if status not in ("all", "pending", "published", "draft", "rejected"):
            status = "all"
        page = max(1, qint(self.query, "page", 1))
        per = 12
        where = "1=1" if status == "all" else "p.status=%s"
        params: tuple = () if status == "all" else (status,)
        total = int(db.scalar(f"SELECT COUNT(*) FROM posts p WHERE {where}", params))
        total_pages = max(1, math.ceil(total / per))
        rows = db.query(
            f"""SELECT p.*, u.username AS author_username, u.display_name AS author_name, u.avatar AS author_avatar,
                       c.name AS category_name, c.color AS category_color, c.slug AS category_slug,
                       (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id) AS comments_count,
                       (SELECT COUNT(*) FROM attachments a WHERE a.post_id=p.id) AS att_count
                FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
                WHERE {where} ORDER BY FIELD(p.status,'pending','published','draft','rejected'), p.updated_at DESC, p.id DESC
                LIMIT %s OFFSET %s""",
            params + (per, (page - 1) * per),
        )
        counts = {r["status"]: int(r["c"]) for r in db.query("SELECT status, COUNT(*) AS c FROM posts GROUP BY status")}
        counts["all"] = sum(counts.values())
        chips = "".join(f'<a class="x-chip{" active" if key == status else ""}" href="/admin/posts?status={key}">{label} {counts.get(key, 0)}</a>' for key, label in (("all", "全部"), ("pending", "待审核"), ("published", "已发布"), ("draft", "草稿"), ("rejected", "未通过")))
        csrf = esc(self.user["_csrf"])
        back = f"/admin/posts?status={status}" + (f"&page={page}" if page > 1 else "")
        items = []
        for p in rows:
            st = p.get("status")
            rs = {"passed": "AI/人工通过", "flagged": "AI 标记", "manual_pass": "管理员通过", "rejected": "已驳回", "none": "未审核"}.get(p.get("review_status"), p.get("review_status") or "")
            actions = f'<a class="x-btn ghost sm" href="{webui.post_url(p["slug"])}" target="_blank">查看</a><a class="x-btn ghost sm" href="/edit/{int(p["id"])}">编辑</a>'
            if st != "published":
                actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/approve"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="x-btn primary sm" type="submit">通过并发布</button></form>'''
            if st in ("pending", "published"):
                actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/reject" class="x-reject-form"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><input class="x-input mini" type="text" name="reason" maxlength="120" placeholder="驳回理由（可选）"><button class="x-btn red sm" type="submit">驳回</button></form>'''
            retry_note = ""
            if st == "pending" and moderation_flow.is_ai_unavailable(p):
                retry_tip = "AI 审核不可用已转人工；5 分钟无人处理会自动重试" + (f"（已重试 {int(p.get('ai_retry_count') or 0)} 次）" if int(p.get('ai_retry_count') or 0) else "")
                actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/ai-retry" data-confirm="现在让 AI 重新审核这篇帖子？"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="x-btn sm" type="submit" title="{esc(retry_tip)}">↻ 让 AI 重试</button></form>'''
                if p.get("ai_retry_after"):
                    retry_note = f' · <span style="color:#b45309;font-weight:700">5 分钟无人处理将自动重试（下次 {esc(webui.fmt_dt(p.get("ai_retry_after")))}，已试 {int(p.get("ai_retry_count") or 0)} 次）</span>'
            if st == "published":
                pin_label = "取消置顶" if p.get("is_pinned") else "置顶"
                pin_action = "unpin" if p.get("is_pinned") else "pin"
                actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/{pin_action}"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="x-btn ghost sm" type="submit">{pin_label}</button></form>'''
            actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/delete" data-confirm="确定永久删除《{esc(p["title"])}》吗？"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="x-btn red sm" type="submit">删除</button></form>'''
            items.append(f'''<article class="x-admin-row">
  <div class="x-admin-row-main">
    <div class="x-admin-row-title"><a href="{webui.post_url(p["slug"])}" target="_blank">{esc(p["title"])}</a>{_status_pill(st)}{_pill("置顶", "dark") if p.get("is_pinned") else ""}</div>
    <div class="x-row-meta"><span>{esc(p.get("author_name") or p["author_username"])}</span><span class="dot">·</span><span>{esc(p.get("category_name") or "未分类")}</span><span class="dot">·</span><span>{int(p["views"] or 0)} 阅读</span><span class="dot">·</span><span>{int(p["comments_count"] or 0)} 评论</span><span class="dot">·</span><span>{int(p["att_count"] or 0)} 附件</span><span class="dot">·</span><span>{esc(webui.fmt_dt(p.get("updated_at")))}</span></div>
    <div class="x-admin-note">审核：{esc(rs)} · {esc(p.get("review_note") or "无说明")}{retry_note}</div>
    <div class="x-admin-actions">{actions}</div>
  </div>
</article>''')
        if not items:
            items.append('<div class="x-empty"><h3>这个筛选下没有文章</h3><p>换个状态看看。</p></div>')
        body = _x_head("文章管理", f"共 {counts.get('all', 0)} 篇。通过、驳回、置顶或删除文章，通过后作者会收到站内通知。", back="/admin") + _admin_subnav("posts") + f'<div class="x-chip-row">{chips}</div>' + "".join(items) + _x_pager(page, total_pages, "/admin/posts", {"status": status if status != "all" else ""})
        self._x_render("文章管理", body, active="admin", rail=False, main_class="x-admin-page")

    def _get_admin_comments(self):
        if not self._admin_guard():
            return
        status = q1(self.query, "status", "pending")
        if status not in ("all", "pending", "approved", "rejected"):
            status = "pending"
        page = max(1, qint(self.query, "page", 1))
        per = 15
        where = "1=1" if status == "all" else "cm.status=%s"
        params: tuple = () if status == "all" else (status,)
        total = int(db.scalar(f"SELECT COUNT(*) FROM comments cm WHERE {where}", params))
        total_pages = max(1, math.ceil(total / per))
        rows = db.query(
            f"""SELECT cm.*, u.username AS author_username, u.display_name AS author_name, u.avatar AS author_avatar,
                       p.title AS post_title, p.slug AS post_slug
                FROM comments cm JOIN users u ON u.id=cm.user_id JOIN posts p ON p.id=cm.post_id
                WHERE {where} ORDER BY FIELD(cm.status,'pending','approved','rejected'), cm.created_at DESC
                LIMIT %s OFFSET %s""",
            params + (per, (page - 1) * per),
        )
        counts = {r["status"]: int(r["c"]) for r in db.query("SELECT status, COUNT(*) AS c FROM comments GROUP BY status")}
        counts["all"] = sum(counts.values())
        chips = "".join(f'<a class="x-chip{" active" if k == status else ""}" href="/admin/comments?status={k}">{label} {counts.get(k, 0)}</a>' for k, label in (("pending", "待复核"), ("approved", "已通过"), ("rejected", "未通过"), ("all", "全部")))
        csrf = esc(self.user["_csrf"])
        back = f"/admin/comments?status={status}"
        items = []
        for c in rows:
            st = c.get("status")
            author = {"username": c["author_username"], "display_name": c.get("author_name"), "avatar": c.get("author_avatar")}
            actions = ""
            if st != "approved":
                actions += f'''<form method="post" action="/admin/comments/{int(c["id"])}/approve"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="x-btn primary sm" type="submit">通过</button></form>'''
            if st != "rejected":
                actions += f'''<form method="post" action="/admin/comments/{int(c["id"])}/reject"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="x-btn ghost sm" type="submit">驳回</button></form>'''
            actions += f'''<form method="post" action="/admin/comments/{int(c["id"])}/delete" data-confirm="确定删除这条评论吗？"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="x-btn red sm" type="submit">删除</button></form>'''
            items.append(f'''<article class="x-admin-row">
  <div class="x-row-meta">{webui.avatar_html(author, "xs")}<a href="{webui.user_url(c["author_username"])}">{esc(c.get("author_name") or c["author_username"])}</a><span class="dot">·</span><span>评论了</span><a href="{webui.post_url(c["post_slug"])}#comment-{int(c["id"])}" target="_blank">《{esc(c.get("post_title") or "")}》</a><span class="dot">·</span><span>{esc(webui.time_ago(c.get("created_at")))}</span>{_status_pill(st)}</div>
  <div class="x-admin-comment">{esc(c.get("content") or "").replace(chr(10), "<br>")}</div>
  <div class="x-admin-note">AI 审核：{esc(c.get("review_note") or "无")}</div>
  <div class="x-admin-actions">{actions}</div>
</article>''')
        if not items:
            items.append('<div class="x-empty"><h3>没有符合条件的评论</h3><p>AI 通过的内容会自动公开，被标记的才会进入待复核队列。</p></div>')
        body = _x_head("评论审核", f"共 {counts.get('all', 0)} 条。被小模型标记的评论会停在这里。", back="/admin") + _admin_subnav("comments") + f'<div class="x-chip-row">{chips}</div>' + "".join(items) + _x_pager(page, total_pages, "/admin/comments", {"status": status})
        self._x_render("评论审核", body, active="admin", rail=False, main_class="x-admin-page")

    def _get_admin_users(self):
        if not self._admin_guard():
            return
        q = q1(self.query, "q").strip()[:60]
        page = max(1, qint(self.query, "page", 1))
        per = 15
        where = "1=1"
        params: list = []
        if q:
            pat = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where = "(u.username LIKE %s OR u.display_name LIKE %s OR u.email LIKE %s)"
            params = [pat, pat, pat]
        total = int(db.scalar(f"SELECT COUNT(*) FROM users u WHERE {where}", tuple(params)))
        total_pages = max(1, math.ceil(total / per))
        rows = db.query(
            f"""SELECT u.*, (SELECT COUNT(*) FROM posts p WHERE p.user_id=u.id) AS posts_count,
                       (SELECT COUNT(*) FROM comments c WHERE c.user_id=u.id) AS comments_count,
                       (SELECT COUNT(*) FROM follows f WHERE f.following_id=u.id) AS followers_count,
                       (SELECT COUNT(*) FROM messages m WHERE m.sender_id=u.id) AS messages_sent
                FROM users u WHERE {where} ORDER BY (u.role='admin') DESC, u.id ASC LIMIT %s OFFSET %s""",
            tuple(params) + (per, (page - 1) * per),
        )
        csrf = esc(self.user["_csrf"])
        back = "/admin/users" + (f"?q={esc(q)}" if q else "")
        items = []
        for u in rows:
            is_self = int(u["id"]) == int(self.user["id"])
            role_badge = _pill("管理员", "dark") if u.get("role") == "admin" else _pill("成员")
            status_badge = _pill("正常", "green") if u.get("status") == "active" else _pill("已封禁", "red")
            actions = ""
            if not is_self:
                next_role = "user" if u.get("role") == "admin" else "admin"
                role_label = "降为用户" if u.get("role") == "admin" else "设为管理员"
                next_status = "banned" if u.get("status") == "active" else "active"
                status_label = "封禁账号" if u.get("status") == "active" else "解除封禁"
                actions += f'''<form method="post" action="/admin/users/{int(u["id"])}/role"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="role" value="{next_role}"><input type="hidden" name="back" value="{esc(back)}"><button class="x-btn ghost sm" type="submit">{role_label}</button></form>
<form method="post" action="/admin/users/{int(u["id"])}/status" data-confirm="确定{status_label} @{esc(u['username'])} 吗？"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="status" value="{next_status}"><input type="hidden" name="back" value="{esc(back)}"><button class="x-btn {'red' if u.get('status') == 'active' else 'primary'} sm" type="submit">{status_label}</button></form>'''
            else:
                actions += '<span class="x-muted">当前登录账号</span>'
            items.append(f'''<article class="x-admin-row">
  <div class="x-admin-user-head">{webui.avatar_html(u, "md")}<div class="x-admin-user-main"><div class="x-admin-user-name"><a href="{webui.user_url(u["username"])}"><b>{esc(u.get("display_name") or u["username"])}</b></a><span class="x-dm-handle">@{esc(u["username"])}</span>{role_badge}{status_badge}</div>
  <div class="x-row-meta"><span>{esc(u["email"])}</span><span class="dot">·</span><span>文章 {int(u.get("posts_count") or 0)}</span><span class="dot">·</span><span>评论 {int(u.get("comments_count") or 0)}</span><span class="dot">·</span><span>粉丝 {int(u.get("followers_count") or 0)}</span><span class="dot">·</span><span>私信 {int(u.get("messages_sent") or 0)}</span></div>
  <div class="x-row-meta"><span>注册 {esc(str(u.get("created_at") or "")[:16])}</span><span class="dot">·</span><span>最近登录 {esc(str(u.get("last_login_at") or "—")[:16])}</span></div></div></div>
  <div class="x-admin-actions">{actions}</div>
</article>''')
        if not items:
            items.append('<div class="x-empty"><h3>没有找到成员</h3></div>')
        search = f'''<div class="x-inline-search"><form class="x-search-box" method="get" action="/admin/users"><span class="x-search-ico">{social_ui.icon("explore", 18)}</span><input type="search" name="q" value="{esc(q)}" placeholder="搜索用户名、显示名或邮箱"><button class="x-btn primary sm" type="submit">搜索</button></form></div>'''
        body = _x_head("成员管理", f"共 {total} 人。可以调整管理员角色、封禁或解封账号。", back="/admin") + _admin_subnav("users") + search + "".join(items) + _x_pager(page, total_pages, "/admin/users", {"q": q})
        self._x_render("成员管理", body, active="admin", rail=False, main_class="x-admin-page")

    def _get_admin_categories(self):
        if not self._admin_guard():
            return
        cats = webui.list_categories()
        csrf = esc(self.user["_csrf"])
        add_form = f'''<section class="x-form-sec">
  <h2>新建分类</h2>
  <form method="post" action="/admin/categories" class="x-form">
    <input type="hidden" name="_csrf" value="{csrf}">
    <div class="x-form-grid2">
      <label class="x-field"><span>名称</span><input class="x-input" type="text" name="name" required maxlength="30" placeholder="例如 读书笔记"></label>
      <label class="x-field"><span>slug</span><input class="x-input" type="text" name="slug" maxlength="30" placeholder="reading"></label>
    </div>
    <label class="x-field"><span>描述</span><input class="x-input" type="text" name="description" maxlength="120" placeholder="这个分类收录什么？"></label>
    <div class="x-form-grid2">
      <label class="x-field"><span>颜色</span><input class="x-input" type="color" name="color" value="#1d9bf0"></label>
      <label class="x-field"><span>排序</span><input class="x-input" type="number" name="sort_order" value="10" min="0" max="999"></label>
    </div>
    <div class="x-form-actions"><button class="x-btn primary" type="submit">创建分类</button></div>
  </form>
</section>'''
        rows = []
        for c in cats:
            rows.append(f'''<article class="x-admin-row">
  <form method="post" action="/admin/categories" class="x-form">
    <input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="id" value="{int(c["id"])}">
    <div class="x-admin-cat-head"><span class="x-cat-dot" style="background:{esc(c.get("color") or "#1d9bf0")}"></span><b>{esc(c["name"])}</b><span class="x-muted">{int(c.get("post_count") or 0)} 篇文章</span><a class="x-mini-link" href="{webui.category_url(c['slug'])}" target="_blank">查看频道</a></div>
    <div class="x-form-grid2">
      <label class="x-field"><span>名称</span><input class="x-input" type="text" name="name" value="{esc(c["name"])}" required maxlength="30"></label>
      <label class="x-field"><span>slug</span><input class="x-input" type="text" name="slug" value="{esc(c["slug"])}" required maxlength="30" pattern="[a-z0-9_-]+"></label>
    </div>
    <label class="x-field"><span>描述</span><input class="x-input" type="text" name="description" value="{esc(c.get("description") or "")}" maxlength="120"></label>
    <div class="x-form-grid2">
      <label class="x-field"><span>颜色</span><input class="x-input" type="color" name="color" value="{esc(c.get("color") or "#1d9bf0")}"></label>
      <label class="x-field"><span>排序</span><input class="x-input" type="number" name="sort_order" value="{int(c.get("sort_order") or 0)}" min="0" max="999"></label>
    </div>
    <div class="x-form-actions"><button class="x-btn primary" type="submit">保存</button></div>
  </form>
  <form method="post" action="/admin/categories/{int(c["id"])}/delete" data-confirm="确定删除分类「{esc(c['name'])}」吗？该分类下的文章会变成未分类。" class="x-admin-del-form"><input type="hidden" name="_csrf" value="{csrf}"><button class="x-btn red sm" type="submit">删除分类</button></form>
</article>''')
        body = _x_head("分类管理", f"{len(cats)} 个频道。分类决定首页频道与文章归属，颜色会用在分类标签上。", back="/admin") + _admin_subnav("categories") + add_form + f'<div class="x-admin-list">{"".join(rows)}</div>'
        self._x_render("分类管理", body, active="admin", rail=False, main_class="x-admin-page")

    def _get_admin_settings(self):
        if not self._admin_guard():
            return
        s = db.settings()
        csrf = esc(self.user["_csrf"])
        def checked(key):
            return " checked" if s.get(key, "0") == "1" else ""
        body = (
            _x_head("站点设置", "修改站点名称、标语、注册与评论策略，保存后全站立即生效。", back="/admin")
            + _admin_subnav("settings")
            + f'''<section class="x-form-sec">
  <h2>基础信息</h2>
  <form method="post" action="/admin/settings" class="x-form">
    <input type="hidden" name="_csrf" value="{csrf}">
    <div class="x-form-grid2">
      <label class="x-field"><span>站点名称</span><input class="x-input" type="text" name="site_name" value="{esc(s.get("site_name", "琮盉"))}" required maxlength="30"></label>
      <label class="x-field"><span>每页文章数（3–30）</span><input class="x-input" type="number" name="posts_per_page" value="{esc(s.get("posts_per_page", "9"))}" min="3" max="30"></label>
    </div>
    <label class="x-field"><span>站点标语</span><input class="x-input" type="text" name="site_tagline" value="{esc(s.get("site_tagline", ""))}" maxlength="120"></label>
    <label class="x-field"><span>站点描述</span><textarea class="x-input x-textarea" name="site_description" rows="2" maxlength="300">{esc(s.get("site_description", ""))}</textarea></label>
    <label class="x-field"><span>SEO 关键词（英文逗号分隔）</span><input class="x-input" type="text" name="site_keywords" value="{esc(s.get("site_keywords", ""))}" maxlength="200"></label>
    <label class="x-field"><span>页脚版权文字</span><input class="x-input" type="text" name="footer_text" value="{esc(s.get("footer_text", ""))}" maxlength="120"></label>
    <h2 class="x-form-sub">开放与审核策略</h2>
    <label class="x-switch"><input type="hidden" name="allow_register" value="0"><input type="checkbox" name="allow_register" value="1"{checked("allow_register")}><span><b>开放新用户注册</b><small>关闭后注册页会显示「注册暂时关闭」</small></span></label>
    <label class="x-switch"><input type="hidden" name="allow_comment" value="0"><input type="checkbox" name="allow_comment" value="1"{checked("allow_comment")}><span><b>允许全站评论</b><small>关闭后所有文章都不能发表评论</small></span></label>
    <label class="x-switch"><input type="hidden" name="comment_need_review" value="0"><input type="checkbox" name="comment_need_review" value="1"{checked("comment_need_review")}><span><b>评论人工复核标记</b><small>开启时更保守：AI 审核通过的评论仍会先进入待复核队列</small></span></label>
    <label class="x-switch"><input type="hidden" name="human_verify_enabled" value="0"><input type="checkbox" name="human_verify_enabled" value="1"{checked("human_verify_enabled")}><span><b>无感真人验证（设备指纹 + 行为检测）</b><small>开启后网页与 Android 自动做设备安全检测，无需答题；明显是自动化/无头环境会被拦截；通过后 7 天内免验证</small></span></label>
    <h2 class="x-form-sub">审核模型与提示词</h2>
    <div class="x-form-grid2">
      <label class="x-field"><span>审核模型（本机 Ollama 已安装）</span><select class="x-input" name="moderation_model">{moderation._admin_model_options()}</select><small>当前生效：{esc(moderation.get_model())}</small></label>
      <label class="x-field"><span>手动指定模型名（可选，优先于下拉）</span><input class="x-input" type="text" name="moderation_model_custom" value="" maxlength="120" placeholder="例如 huihui_ai/qwen3-abliterated:0.6b / qwen3:4b"></label>
      <label class="x-field"><span>审核等待超时（秒）</span><input class="x-input" type="number" name="moderation_timeout" value="{esc(str(moderation.get_timeout()))}" min="30" max="600"><small>2B 模型冷加载较慢，默认等 240 秒；超时才会转入 AI 重试/人工队列。</small></label>
    </div>
    <label class="x-field"><span>帖子 / 文章审核提示词</span><textarea class="x-input x-textarea" name="moderation_prompt" rows="7" maxlength="4000">{esc(moderation.current_prompt("post"))}</textarea><small>可用 {{title}} 和 {{content}} 占位；留空恢复默认。想让小模型输出 JSON 并包含 decision / reason，若提示词里没写会自动补上输出格式要求。</small></label>
    <label class="x-field"><span>评论 / 回复审核提示词</span><textarea class="x-input x-textarea" name="moderation_comment_prompt" rows="5" maxlength="4000">{esc(moderation.current_prompt("comment"))}</textarea><small>可用 {{content}} 占位；留空恢复默认。</small></label>
    <div class="x-form-actions"><button class="x-btn primary" type="submit">保存站点设置</button></div>
  </form>
</section>
<section class="x-form-sec">
  <h2>系统信息</h2>
  <dl class="x-kv">
    <div><dt>Python</dt><dd>{esc(sys.version.split()[0])}</dd></div>
    <div><dt>数据库</dt><dd>MySQL · {esc(db.DB_CFG.get("host", "127.0.0.1"))}:{esc(str(db.DB_CFG.get("port", 3306)))} / {esc(db.DB_NAME)}</dd></div>
    <div><dt>审核模型</dt><dd>Ollama · {esc(moderation.get_model())}</dd></div>
    <div><dt>当前全站主题</dt><dd>{esc(s.get("active_theme", "clean"))}</dd></div>
    <div><dt>上传目录</dt><dd>{esc(str(media.UPLOADS))}</dd></div>
  </dl>
  <div class="x-sys-links"><a class="x-btn ghost sm" href="/pulse" target="_blank">打开今日热点</a><a class="x-btn ghost sm" href="/themes">主题管理</a><a class="x-btn ghost sm" href="/plugins">插件管理</a></div>
</section>'''
        )
        self._x_render("站点设置", body, active="admin", rail=False, main_class="x-admin-page")