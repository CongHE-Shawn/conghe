#!/usr/bin/env python3
"""Admin panel routes for 琮盉."""
from __future__ import annotations

import hashlib
import math
import re
import sys
import time

import db
import human_verify
import media
import moderation
import moderation_flow
import webui
from webui import esc, q1, qint

ADMIN_TABS = [
    ("/admin", "📊 仪表盘", "dashboard"),
    ("/admin/posts", "📝 文章审核", "posts"),
    ("/admin/comments", "💬 评论审核", "comments"),
    ("/admin/users", "👥 成员管理", "users"),
    ("/admin/categories", "🗂️ 分类管理", "categories"),
    ("/admin/settings", "⚙️ 站点设置", "settings"),
]


class AdminRoutes:
    def _admin_guard(self) -> bool:
        if not self.user:
            self._redirect("/login", next=self.path_dec)
            return False
        if self.user.get("role") != "admin":
            self._error(403, "管理员专属区域", "这里只有管理员可以进入。如果你认为自己应有权限，请联系站长。")
            return False
        return True

    def _admin_nav(self, active: str) -> str:
        links = "".join(
            f'<a class="admin-tab{" active" if key == active else ""}" href="{url}">{label}</a>'
            for url, label, key in ADMIN_TABS
        )
        return f'<nav class="admin-nav card">{links}<a class="admin-tab side" href="/" target="_blank">🌐 查看前台</a></nav>'

    # ------------------------------------------------------------ dashboard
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
        pp_html = "".join(f'''<a class="dash-row" href="/edit/{int(p["id"])}">{webui.avatar_html({"username": p["author_username"], "display_name": p["author_name"], "avatar": p.get("author_avatar")}, "sm")}<div class="dash-row-main"><b>{esc(p["title"])}</b><small>{esc(p.get("author_name") or p["author_username"])} · {esc(webui.time_ago(p.get("updated_at") or p.get("created_at")))} · {esc(p.get("review_note") or "")}</small></div><span class="badge status-pending">待复核</span></a>''' for p in pending_posts) or '<div class="dash-empty">🎉 没有待审核的文章，社区很干净。</div>'
        pc_html = "".join(f'''<div class="dash-row"><div class="dash-row-main"><b>{esc(str(c["content"])[:80])}</b><small>{esc(c.get("author_name") or c["author_username"])} 评论了《{esc(c.get("post_title") or "")}》· {esc(c.get("review_note") or "")}</small></div><div class="dash-row-actions"><form method="post" action="/admin/comments/{int(c["id"])}/approve" class="inline-form"><input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}"><input type="hidden" name="back" value="/admin"><button class="btn primary sm" type="submit">通过</button></form><form method="post" action="/admin/comments/{int(c["id"])}/reject" class="inline-form"><input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}"><input type="hidden" name="back" value="/admin"><button class="btn danger-ghost sm" type="submit">驳回</button></form></div></div>''' for c in pending_comments) or '<div class="dash-empty">💬 没有待复核的评论。</div>'
        users_html = "".join(f'''<a class="dash-row" href="{webui.user_url(u["username"])}">{webui.avatar_html(u, "sm")}<div class="dash-row-main"><b>{esc(u.get("display_name") or u["username"])}</b><small>@{esc(u["username"])} · {esc(str(u.get("created_at") or "")[:10])} 加入</small></div><span class="badge {'hot' if u.get('role') == 'admin' else ''}">{'管理员' if u.get('role') == 'admin' else '成员'}</span></a>''' for u in latest_users)
        b = webui.pulse_brief()
        pulse_txt = f"{b['date_cn']} · {b['articles']} 篇情报 · {b['source_ok']}/{b['source_total']} 信源" if b else "快照尚未生成"
        body = f'''<section class="page-hero compact admin-hero">
  <div><div class="eyebrow">CONSOLE</div><h1>控制台 <small>欢迎回来，{esc(self.user.get("display_name") or self.user["username"])}</small></h1><p>审核内容、管理成员与分类、调整站点设置，并随时回到前台看看自己的社区。</p></div>
  <div class="hero-actions"><a class="btn primary" href="/write">✍️ 写文章</a><a class="btn ghost" href="/pulse" target="_blank">📡 今日脉冲</a></div>
</section>
{self._admin_nav("dashboard")}
<div class="dash-stats">
  <a class="dash-stat card" href="/admin/posts?status=published"><span class="ds-icon">📝</span><div><b>{stats["published"]}</b><span>已发布文章</span></div><small>共 {stats["posts"]} 篇</small></a>
  <a class="dash-stat card highlight" href="/admin/posts?status=pending"><span class="ds-icon">🛡️</span><div><b>{stats["pending"]}</b><span>待审核文章</span></div><small>草稿 {stats["draft"]} · 未通过 {stats["rejected"]}</small></a>
  <a class="dash-stat card" href="/admin/comments?status=pending"><span class="ds-icon">💬</span><div><b>{stats["comments_pending"]}</b><span>待复核评论</span></div><small>共 {stats["comments"]} 条评论</small></a>
  <a class="dash-stat card" href="/admin/users"><span class="ds-icon">👥</span><div><b>{stats["active_users"]}</b><span>正常成员</span></div><small>共 {stats["users"]} 个账号</small></a>
  <a class="dash-stat card" href="/themes"><span class="ds-icon">🎨</span><div><b>{stats["themes"]}</b><span>已安装主题</span></div><small>全站：{esc(db.setting("active_theme", "clean"))}</small></a>
  <a class="dash-stat card" href="/plugins"><span class="ds-icon">🧩</span><div><b>{stats["plugins_on"]}/{stats["plugins"]}</b><span>插件运行中</span></div><small>附件 {stats["attachments"]} 个</small></a>
</div>
<div class="dash-grid">
  <section class="card dash-panel"><div class="panel-head"><h3>🛡️ 待审核文章 <small>{stats["pending"]}</small></h3><a class="mini-link" href="/admin/posts?status=pending">全部 →</a></div><div class="dash-list">{pp_html}</div></section>
  <section class="card dash-panel"><div class="panel-head"><h3>💬 待复核评论 <small>{stats["comments_pending"]}</small></h3><a class="mini-link" href="/admin/comments?status=pending">全部 →</a></div><div class="dash-list">{pc_html}</div></section>
  <section class="card dash-panel"><div class="panel-head"><h3>👥 最新成员</h3><a class="mini-link" href="/admin/users">管理 →</a></div><div class="dash-list">{users_html}</div></section>
  <section class="card dash-panel pulse-panel"><div class="panel-head"><h3>📡 今日脉冲状态</h3><a class="mini-link" href="/pulse" target="_blank">打开面板 →</a></div><p class="pulse-status-line">{esc(pulse_txt)}</p><p class="muted small">{(esc(b["headline"]) if b else "今日脉冲尚未生成快照，可进入面板点击刷新。")}</p><div class="pulse-panel-actions"><a class="btn ghost sm" href="/pulse" target="_blank">查看面板</a><span class="muted small">审核模型：{esc(db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b"))} · 未读私信 {stats["messages_unread"]}</span></div></section>
</div>'''
        self._html(webui.layout(title="控制台", body=body, user=self.user, query=self.query, active="admin"))

    # ------------------------------------------------------------ posts admin
    def _get_admin_posts(self):
        if not self._admin_guard():
            return
        status = q1(self.query, "status", "all")
        if status not in ("all", "pending", "published", "draft", "rejected"):
            status = "all"
        page = qint(self.query, "page", 1)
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
        tabs = []
        for key, label in (("all", "全部"), ("pending", "待审核"), ("published", "已发布"), ("draft", "草稿"), ("rejected", "未通过")):
            tabs.append(f'<a class="filter-tab{" active" if key == status else ""}" href="/admin/posts?status={key}">{label} <span>{counts.get(key, 0)}</span></a>')
        csrf = esc(self.user["_csrf"])
        back = f"/admin/posts?status={status}" + (f"&page={page}" if page > 1 else "")
        items = []
        for p in rows:
            st = p.get("status")
            st_badge = f'<span class="badge status-{esc(st)}">{esc(webui._status_label(st))}</span>'
            rs = {"passed": "AI/人工通过", "flagged": "AI 标记", "manual_pass": "管理员通过", "rejected": "已驳回", "none": "未审核"}.get(p.get("review_status"), p.get("review_status") or "")
            actions = f'<a class="btn ghost sm" href="{webui.post_url(p["slug"])}" target="_blank">查看</a><a class="btn ghost sm" href="/edit/{int(p["id"])}">编辑</a>'
            if st != "published":
                actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/approve" class="inline-form"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="btn primary sm" type="submit">✓ 通过并发布</button></form>'''
            if st in ("pending", "published"):
                actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/reject" class="inline-form reject-form"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><input class="input mini-input" type="text" name="reason" maxlength="120" placeholder="驳回理由（可选）"><button class="btn danger-ghost sm" type="submit">驳回</button></form>'''
            if st == "pending" and moderation_flow.is_ai_unavailable(p):
                retry_tip = "AI 审核不可用已转人工；5 分钟无人处理会自动重试" + (f"（已重试 {int(p.get('ai_retry_count') or 0)} 次）" if int(p.get('ai_retry_count') or 0) else "")
                actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/ai-retry" class="inline-form" data-confirm="现在让 AI 重新审核这篇帖子？"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="btn sm" type="submit" title="{esc(retry_tip)}">↻ 让 AI 重试</button></form>'''
            if st == "published":
                pin_label = "取消置顶" if p.get("is_pinned") else "置顶"
                pin_action = "unpin" if p.get("is_pinned") else "pin"
                actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/{pin_action}" class="inline-form"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="btn ghost sm" type="submit">{pin_label}</button></form>'''
            actions += f'''<form method="post" action="/admin/posts/{int(p["id"])}/delete" class="inline-form" data-confirm="确定永久删除《{esc(p["title"])}》吗？"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="btn danger-ghost sm" type="submit">删除</button></form>'''
            author = {"username": p["author_username"], "display_name": p.get("author_name"), "avatar": p.get("author_avatar")}
            items.append(f'''<article class="admin-row card">
  <div class="admin-row-main">
    <div class="admin-row-title"><a href="{webui.post_url(p["slug"])}" target="_blank">{esc(p["title"])}</a>{st_badge}{'<span class="badge pin">置顶</span>' if p.get("is_pinned") else ''}</div>
    <div class="admin-row-meta">{webui.category_pill(p)} · {webui.author_chip(author, "sm")} · 👁 {int(p["views"] or 0)} · 💬 {int(p["comments_count"] or 0)} · 📎 {int(p["att_count"] or 0)} · 更新于 {esc(webui.fmt_dt(p.get("updated_at")))}</div>
    <div class="admin-row-note"><b>审核：</b>{esc(rs)} · {esc(p.get("review_note") or "无说明")}{f' · <span style="color:#b45309;font-weight:700">AI 自动重试：{esc(webui.fmt_dt(p.get("ai_retry_after")))}（已试 {int(p.get("ai_retry_count") or 0)} 次）</span>' if st == "pending" and p.get("ai_retry_after") else ''}</div>
  </div>
  <div class="admin-row-actions">{actions}</div>
</article>''')
        if not items:
            items.append('<div class="empty-state card"><div class="empty-icon">📭</div><h3>这个筛选下没有文章</h3><p>换个状态看看，或者回到前台等待新的投稿。</p></div>')
        body = f'''<section class="page-hero compact"><div><div class="eyebrow">CONTENT OPS</div><h1>文章管理 <small>共 {counts.get("all", 0)} 篇</small></h1><p>通过、驳回、置顶或删除文章。通过后作者会立即收到站内通知。</p></div></section>
{self._admin_nav("posts")}
<div class="filter-tabs">{"".join(tabs)}</div>
<div class="admin-list">{"".join(items)}</div>
{webui.pagination_html(page, total_pages, "/admin/posts", {"status": status if status != "all" else ""})}'''
        self._html(webui.layout(title="文章管理", body=body, user=self.user, query=self.query, active="admin"))

    def _admin_back(self, default: str = "/admin/posts") -> str:
        back = self._get("back") or default
        if not back.startswith("/admin") or back.startswith("//"):
            return default
        return back

    def _post_admin_post_action(self, pid: int, action: str):
        if not self._admin_guard():
            return
        back = self._admin_back("/admin/posts")
        post = db.one("SELECT * FROM posts WHERE id=%s", (pid,))
        if not post:
            return self._redirect(back, err="文章不存在")
        csrf = ""
        author_url = webui.post_url(post["slug"])
        if action in ("approve", "publish"):
            note = "管理员人工审核通过" if action == "approve" else "管理员直接发布"
            db.execute(
                "UPDATE posts SET status='published', review_status='manual_pass', review_note=%s, published_at=IFNULL(published_at, NOW()), updated_at=NOW() WHERE id=%s",
                (note, pid),
            )
            if int(post["user_id"]) != int(self.user["id"]):
                self._notify(int(post["user_id"]), int(self.user["id"]), "audit", f"你的文章《{post['title']}》已通过审核并发布 🎉", author_url)
            return self._redirect(back, msg=f"已通过并发布《{post['title']}》")
        if action == "ai-retry":
            ok, msg, newpost = moderation_flow.retry_post_with_ai(pid, manual=True)
            return self._redirect(back, msg=msg) if ok else self._redirect(back, err=msg)
        if action == "reject":
            reason = self._get("reason").strip()[:180] or "管理员未通过审核，请修改后重新提交"
            db.execute(
                "UPDATE posts SET status='rejected', review_status='rejected', review_note=%s, published_at=NULL, updated_at=NOW() WHERE id=%s",
                (reason, pid),
            )
            if int(post["user_id"]) != int(self.user["id"]):
                self._notify(int(post["user_id"]), int(self.user["id"]), "audit", f"你的文章《{post['title']}》未通过审核：{reason}", f"/edit/{pid}")
            return self._redirect(back, msg=f"已驳回《{post['title']}》并通知作者")
        if action in ("pin", "unpin"):
            val = 1 if action == "pin" else 0
            db.execute("UPDATE posts SET is_pinned=%s WHERE id=%s", (val, pid))
            return self._redirect(back, msg=f"已{'置顶' if val else '取消置顶'}《{post['title']}》")
        if action == "delete":
            self._delete_post(pid)
            return self._redirect(back, msg=f"已删除《{post['title']}》")
        return self._redirect(back, err="未知操作")

    # ------------------------------------------------------------ comments admin
    def _get_admin_comments(self):
        if not self._admin_guard():
            return
        status = q1(self.query, "status", "pending")
        if status not in ("all", "pending", "approved", "rejected"):
            status = "pending"
        page = qint(self.query, "page", 1)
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
        tabs = "".join(f'<a class="filter-tab{" active" if k == status else ""}" href="/admin/comments?status={k}">{label} <span>{counts.get(k, 0)}</span></a>' for k, label in (("pending", "待复核"), ("approved", "已通过"), ("rejected", "未通过"), ("all", "全部")))
        csrf = esc(self.user["_csrf"])
        back = f"/admin/comments?status={status}"
        items = []
        for c in rows:
            st = c.get("status")
            author = {"username": c["author_username"], "display_name": c.get("author_name"), "avatar": c.get("author_avatar")}
            actions = ""
            if st != "approved":
                actions += f'''<form method="post" action="/admin/comments/{int(c["id"])}/approve" class="inline-form"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="btn primary sm" type="submit">✓ 通过</button></form>'''
            if st != "rejected":
                actions += f'''<form method="post" action="/admin/comments/{int(c["id"])}/reject" class="inline-form"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="btn danger-ghost sm" type="submit">驳回</button></form>'''
            actions += f'''<form method="post" action="/admin/comments/{int(c["id"])}/delete" class="inline-form" data-confirm="确定删除这条评论吗？"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="back" value="{esc(back)}"><button class="btn danger-ghost sm" type="submit">删除</button></form>'''
            items.append(f'''<article class="admin-row comment-admin card{' pending' if st == 'pending' else ''}">
  <div class="admin-row-main">
    <div class="admin-row-meta">{webui.author_chip(author, "sm")} 评论了 <a href="{webui.post_url(c["post_slug"])}#comment-{int(c["id"])}" target="_blank">《{esc(c.get("post_title") or "")}》</a> · {esc(webui.time_ago(c.get("created_at")))} <span class="badge status-{esc(st)}">{esc(webui._status_label(st))}</span></div>
    <div class="admin-comment-text">{esc(c.get("content") or "").replace(chr(10), "<br>")}</div>
    <div class="admin-row-note"><b>AI 审核：</b>{esc(c.get("review_note") or "无")}</div>
  </div>
  <div class="admin-row-actions">{actions}</div>
</article>''')
        if not items:
            items.append('<div class="empty-state card"><div class="empty-icon">💬</div><h3>没有符合条件的评论</h3><p>AI 通过的内容会自动公开，被标记的才会进入待复核队列。</p></div>')
        body = f'''<section class="page-hero compact"><div><div class="eyebrow">COMMENT OPS</div><h1>评论审核 <small>共 {counts.get("all", 0)} 条</small></h1><p>被小模型标记的评论会停在这里。通过后通知评论作者，驳回后也会告知原因（AI 审核说明）。</p></div></section>
{self._admin_nav("comments")}
<div class="filter-tabs">{tabs}</div>
<div class="admin-list">{"".join(items)}</div>
{webui.pagination_html(page, total_pages, "/admin/comments", {"status": status})}'''
        self._html(webui.layout(title="评论审核", body=body, user=self.user, query=self.query, active="admin"))

    def _post_admin_comment_action(self, cid: int, action: str):
        if not self._admin_guard():
            return
        back = self._admin_back("/admin/comments")
        c = db.one("SELECT * FROM comments WHERE id=%s", (cid,))
        if not c:
            return self._redirect(back, err="评论不存在")
        if action == "approve":
            db.execute("UPDATE comments SET status='approved' WHERE id=%s", (cid,))
            if int(c["user_id"]) != int(self.user["id"]):
                self._notify(int(c["user_id"]), int(self.user["id"]), "audit", "你的评论已通过人工审核并公开显示", f"/post/{self._slug_for_post(int(c['post_id']))}#comment-{cid}")
            return self._redirect(back, msg="评论已通过并公开")
        if action == "reject":
            db.execute("UPDATE comments SET status='rejected', review_note=%s WHERE id=%s", ("管理员人工复核未通过", cid))
            if int(c["user_id"]) != int(self.user["id"]):
                self._notify(int(c["user_id"]), int(self.user["id"]), "audit", "你的评论未通过人工复核，未公开显示", "/notifications")
            return self._redirect(back, msg="评论已驳回")
        if action == "delete":
            db.execute("DELETE FROM comments WHERE id=%s", (cid,))
            return self._redirect(back, msg="评论已删除")
        return self._redirect(back, err="未知操作")

    def _slug_for_post(self, pid: int) -> str:
        row = db.one("SELECT slug FROM posts WHERE id=%s", (pid,))
        return row["slug"] if row else ""

    # ------------------------------------------------------------ users admin
    def _get_admin_users(self):
        if not self._admin_guard():
            return
        q = q1(self.query, "q").strip()[:60]
        page = qint(self.query, "page", 1)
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
            role_badge = '<span class="badge hot">管理员</span>' if u.get("role") == "admin" else '<span class="badge">成员</span>'
            status_badge = '<span class="badge status-approved">正常</span>' if u.get("status") == "active" else '<span class="badge status-rejected">已封禁</span>'
            actions = ""
            if not is_self:
                next_role = "user" if u.get("role") == "admin" else "admin"
                role_label = "降为用户" if u.get("role") == "admin" else "设为管理员"
                next_status = "banned" if u.get("status") == "active" else "active"
                status_label = "封禁账号" if u.get("status") == "active" else "解除封禁"
                actions += f'''<form method="post" action="/admin/users/{int(u["id"])}/role" class="inline-form"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="role" value="{next_role}"><input type="hidden" name="back" value="{esc(back)}"><button class="btn ghost sm" type="submit">{role_label}</button></form>
<form method="post" action="/admin/users/{int(u["id"])}/status" class="inline-form" data-confirm="确定{status_label} @{esc(u['username'])} 吗？"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="status" value="{next_status}"><input type="hidden" name="back" value="{esc(back)}"><button class="btn {'danger-ghost' if u.get('status') == 'active' else 'primary'} sm" type="submit">{status_label}</button></form>'''
            else:
                actions += '<span class="muted small">这是你当前登录的账号</span>'
            items.append(f'''<article class="admin-row card">
  <div class="admin-row-main">
    <div class="admin-row-meta">{webui.author_chip(u, "md")} <span class="handle">@{esc(u["username"])}</span> {role_badge} {status_badge}</div>
    <div class="admin-row-note">📧 {esc(u["email"])} · 文章 {int(u.get("posts_count") or 0)} · 评论 {int(u.get("comments_count") or 0)} · 粉丝 {int(u.get("followers_count") or 0)} · 发私信 {int(u.get("messages_sent") or 0)} · 注册 {esc(str(u.get("created_at") or "")[:16])} · 最近登录 {esc(str(u.get("last_login_at") or "—")[:16])}</div>
  </div>
  <div class="admin-row-actions">{actions}</div>
</article>''')
        if not items:
            items.append('<div class="empty-state card"><div class="empty-icon">👥</div><h3>没有找到成员</h3></div>')
        body = f'''<section class="page-hero compact"><div><div class="eyebrow">PEOPLE OPS</div><h1>成员管理 <small>共 {total} 人</small></h1><p>查看成员资料、调整管理员角色、封禁或解封账号。被封禁的成员会立即失去登录状态。</p></div><form class="search-form" method="get" action="/admin/users"><input class="input" type="search" name="q" value="{esc(q)}" placeholder="搜索用户名、显示名或邮箱…"><button class="btn primary" type="submit">搜索</button></form></section>
{self._admin_nav("users")}
<div class="admin-list">{"".join(items)}</div>
{webui.pagination_html(page, total_pages, "/admin/users", {"q": q})}'''
        self._html(webui.layout(title="成员管理", body=body, user=self.user, query=self.query, active="admin"))

    def _post_admin_user_action(self, uid: int, action: str):
        if not self._admin_guard():
            return
        back = self._admin_back("/admin/users")
        u = db.one("SELECT * FROM users WHERE id=%s", (uid,))
        if not u:
            return self._redirect(back, err="成员不存在")
        if uid == int(self.user["id"]):
            return self._redirect(back, err="不能修改自己的角色或封禁自己")
        if action == "role":
            new_role = self._get("role")
            if new_role not in ("admin", "user"):
                new_role = "user" if u.get("role") == "admin" else "admin"
            db.execute("UPDATE users SET role=%s WHERE id=%s", (new_role, uid))
            self._notify(uid, int(self.user["id"]), "admin", f"你的账号角色已被管理员调整为「{'管理员' if new_role == 'admin' else '普通成员'}」", "/")
            return self._redirect(back, msg=f"已将 @{u['username']} 设为{'管理员' if new_role == 'admin' else '普通成员'}")
        if action == "status":
            new_status = self._get("status")
            if new_status not in ("active", "banned"):
                new_status = "banned" if u.get("status") == "active" else "active"
            db.execute("UPDATE users SET status=%s WHERE id=%s", (new_status, uid))
            if new_status == "banned":
                db.execute("DELETE FROM sessions WHERE user_id=%s", (uid,))
            else:
                self._notify(uid, int(self.user["id"]), "admin", "你的账号已解除封禁，欢迎回来。", "/")
            return self._redirect(back, msg=f"已{'封禁' if new_status == 'banned' else '解封'} @{u['username']}")
        return self._redirect(back, err="未知操作")

    # ------------------------------------------------------------ categories admin
    def _get_admin_categories(self):
        if not self._admin_guard():
            return
        cats = webui.list_categories()
        csrf = esc(self.user["_csrf"])
        add_form = f'''<section class="card cat-admin-add">
  <h3>➕ 新建分类</h3>
  <form method="post" action="/admin/categories" class="cat-form">
    <input type="hidden" name="_csrf" value="{csrf}">
    <label class="field"><span>名称</span><input class="input" type="text" name="name" required maxlength="30" placeholder="例如 读书笔记"></label>
    <label class="field"><span>slug <small>可选，小写字母数字连字符</small></span><input class="input" type="text" name="slug" maxlength="30" placeholder="reading"></label>
    <label class="field"><span>描述</span><input class="input" type="text" name="description" maxlength="120" placeholder="这个分类收录什么？"></label>
    <label class="field narrow"><span>颜色</span><input class="input color-input" type="color" name="color" value="#42e8ff"></label>
    <label class="field narrow"><span>排序</span><input class="input" type="number" name="sort_order" value="10" min="0" max="999"></label>
    <button class="btn primary" type="submit">创建分类</button>
  </form>
</section>'''
        rows = []
        for c in cats:
            rows.append(f'''<article class="card cat-admin-row">
  <form method="post" action="/admin/categories" class="cat-form">
    <input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="id" value="{int(c["id"])}">
    <label class="field"><span>名称</span><input class="input" type="text" name="name" value="{esc(c["name"])}" required maxlength="30"></label>
    <label class="field"><span>slug</span><input class="input" type="text" name="slug" value="{esc(c["slug"])}" required maxlength="30" pattern="[a-z0-9_-]+"></label>
    <label class="field grow"><span>描述</span><input class="input" type="text" name="description" value="{esc(c.get("description") or "")}" maxlength="120"></label>
    <label class="field narrow"><span>颜色</span><input class="input color-input" type="color" name="color" value="{esc(c.get("color") or "#42e8ff")}"></label>
    <label class="field narrow"><span>排序</span><input class="input" type="number" name="sort_order" value="{int(c.get("sort_order") or 0)}" min="0" max="999"></label>
    <button class="btn ghost" type="submit">保存</button>
  </form>
  <div class="cat-row-meta"><span class="cat-dot" style="--cat:{esc(c.get("color") or "#42e8ff")}"></span><span>文章 {int(c.get("post_count") or 0)} 篇</span><a class="mini-link" href="{webui.category_url(c['slug'])}" target="_blank">查看频道 →</a>
  <form method="post" action="/admin/categories/{int(c["id"])}/delete" class="inline-form" data-confirm="确定删除分类「{esc(c['name'])}」吗？该分类下的文章会变成未分类。"><input type="hidden" name="_csrf" value="{csrf}"><button class="btn danger-ghost sm" type="submit">删除分类</button></form></div>
</article>''')
        body = f'''<section class="page-hero compact"><div><div class="eyebrow">TAXONOMY</div><h1>分类管理 <small>{len(cats)} 个频道</small></h1><p>分类决定首页频道与文章归属，颜色会用在分类标签与默认封面装饰上。</p></div></section>
{self._admin_nav("categories")}
{add_form}
<div class="cat-admin-list">{"".join(rows)}</div>'''
        self._html(webui.layout(title="分类管理", body=body, user=self.user, query=self.query, active="admin"))

    def _post_admin_categories(self):
        if not self._admin_guard():
            return
        cid_raw = self._get("id").strip()
        name = self._get("name").strip()[:30]
        if not name:
            return self._redirect("/admin/categories", err="分类名称不能为空")
        slug_raw = self._get("slug").strip().lower()
        slug = re.sub(r"[^a-z0-9_-]+", "-", slug_raw).strip("-")[:30]
        if not slug:
            slug = "cat-" + hashlib.md5(name.encode("utf-8")).hexdigest()[:6]
        desc = self._get("description").strip()[:120]
        color = self._get("color").strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", color):
            color = "#42e8ff"
        try:
            sort_order = max(0, min(999, int(self._get("sort_order", "10") or 10)))
        except ValueError:
            sort_order = 10
        try:
            if cid_raw.isdigit():
                cid = int(cid_raw)
                if not db.one("SELECT id FROM categories WHERE id=%s", (cid,)):
                    return self._redirect("/admin/categories", err="分类不存在")
                if db.one("SELECT id FROM categories WHERE slug=%s AND id<>%s", (slug, cid)):
                    return self._redirect("/admin/categories", err=f"slug「{slug}」已被其他分类占用")
                db.execute("UPDATE categories SET name=%s, slug=%s, description=%s, color=%s, sort_order=%s WHERE id=%s",
                           (name, slug, desc, color, sort_order, cid))
                return self._redirect("/admin/categories", msg=f"分类「{name}」已更新")
            if db.one("SELECT id FROM categories WHERE slug=%s", (slug,)):
                return self._redirect("/admin/categories", err=f"slug「{slug}」已存在，请换一个")
            db.execute("INSERT INTO categories (name, slug, description, color, sort_order) VALUES (%s,%s,%s,%s,%s)",
                       (name, slug, desc, color, sort_order))
            return self._redirect("/admin/categories", msg=f"分类「{name}」已创建")
        except Exception as exc:  # noqa: BLE001
            return self._redirect("/admin/categories", err=f"保存失败：{exc}")

    def _post_admin_category_delete(self, cid: int):
        if not self._admin_guard():
            return
        row = db.one("SELECT * FROM categories WHERE id=%s", (cid,))
        if not row:
            return self._redirect("/admin/categories", err="分类不存在")
        db.execute("UPDATE posts SET category_id=NULL WHERE category_id=%s", (cid,))
        db.execute("DELETE FROM categories WHERE id=%s", (cid,))
        return self._redirect("/admin/categories", msg=f"分类「{row['name']}」已删除，原文章已转为未分类")

    # ------------------------------------------------------------ site settings
    def _get_admin_settings(self):
        if not self._admin_guard():
            return
        s = db.settings()
        csrf = esc(self.user["_csrf"])
        def checked(key):
            return " checked" if s.get(key, "0") == "1" else ""

        body = f'''<section class="page-hero compact"><div><div class="eyebrow">SYSTEM CONFIG</div><h1>站点设置 <small>琮盉核心参数</small></h1><p>修改站点名称、标语、注册与评论策略、每页文章数等。保存后全站立即生效。</p></div></section>
{self._admin_nav("settings")}
<div class="settings-grid">
  <section class="card settings-card wide">
    <h2>基础信息</h2>
    <form method="post" action="/admin/settings" class="form-stack">
      <input type="hidden" name="_csrf" value="{csrf}">
      <div class="field-row">
        <label class="field"><span>站点名称</span><input class="input" type="text" name="site_name" value="{esc(s.get("site_name", "琮盉"))}" required maxlength="30"></label>
        <label class="field"><span>每页文章数 <small>3–30</small></span><input class="input" type="number" name="posts_per_page" value="{esc(s.get("posts_per_page", "9"))}" min="3" max="30"></label>
      </div>
      <label class="field"><span>站点标语</span><input class="input" type="text" name="site_tagline" value="{esc(s.get("site_tagline", ""))}" maxlength="120"></label>
      <label class="field"><span>站点描述 <small>用于 SEO 与页脚</small></span><textarea class="input textarea" name="site_description" rows="2" maxlength="300">{esc(s.get("site_description", ""))}</textarea></label>
      <label class="field"><span>SEO 关键词 <small>英文逗号分隔</small></span><input class="input" type="text" name="site_keywords" value="{esc(s.get("site_keywords", ""))}" maxlength="200"></label>
      <label class="field"><span>页脚版权文字</span><input class="input" type="text" name="footer_text" value="{esc(s.get("footer_text", ""))}" maxlength="120"></label>
      <h2 class="mt">开放与审核策略</h2>
      <label class="switch-line"><input type="hidden" name="allow_register" value="0"><input type="checkbox" name="allow_register" value="1"{checked("allow_register")}><span><b>开放新用户注册</b><small>关闭后注册页会显示「注册暂时关闭」</small></span></label>
      <label class="switch-line"><input type="hidden" name="allow_comment" value="0"><input type="checkbox" name="allow_comment" value="1"{checked("allow_comment")}><span><b>允许全站评论</b><small>关闭后所有文章都不能发表评论</small></span></label>
      <label class="switch-line"><input type="hidden" name="comment_need_review" value="0"><input type="checkbox" name="comment_need_review" value="1"{checked("comment_need_review")}><span><b>评论人工复核标记</b><small>开启时更保守：AI 审核通过的评论仍会先进入待复核队列（默认关闭时 AI 通过即公开，被标记才转人工）</small></span></label>
      <label class="switch-line"><input type="hidden" name="human_verify_enabled" value="0"><input type="checkbox" name="human_verify_enabled" value="1"{checked("human_verify_enabled")}><span><b>无感真人验证（设备指纹 + 行为检测）</b><small>开启后网页与 Android 自动做设备安全检测，无需答题；明显是自动化/无头环境会被拦截；通过后 7 天内免验证</small></span></label>
      <h2 class="mt">审核模型与提示词</h2>
      <label class="field"><span>审核模型 <small>来自本机 Ollama 已安装模型</small></span><select class="input" name="moderation_model">{moderation._admin_model_options() if hasattr(moderation, "_admin_model_options") else ""}</select></label>
      <label class="field"><span>手动指定模型名 <small>可选，填了优先于上面的下拉选择</small></span><input class="input" type="text" name="moderation_model_custom" value="" placeholder="例如 huihui_ai/qwen3-abliterated:0.6b / qwen3:4b"></label>
      <label class="field"><span>审核等待超时（秒） <small>模型加载/排队较慢时自动多等一会儿，30–600</small></span><input class="input" type="number" name="moderation_timeout" value="{esc(str(moderation.get_timeout()))}" min="30" max="600"></label>
      <label class="field"><span>帖子 / 文章审核提示词 <small>支持 {{title}} {{content}} 占位，留空恢复默认</small></span><textarea class="input textarea" name="moderation_prompt" rows="6">{esc(moderation.current_prompt("post"))}</textarea></label>
      <label class="field"><span>评论 / 回复审核提示词 <small>支持 {{content}} 占位，留空恢复默认</small></span><textarea class="input textarea" name="moderation_comment_prompt" rows="5">{esc(moderation.current_prompt("comment"))}</textarea></label>
      <button class="btn primary" type="submit">保存站点设置</button>
    </form>
  </section>
  <section class="card settings-card">
    <h2>系统信息</h2>
    <dl class="kv-list">
      <div><dt>Python</dt><dd>{esc(sys.version.split()[0])}</dd></div>
      <div><dt>数据库</dt><dd>MySQL · {esc(db.DB_CFG.get("host", "127.0.0.1"))}:{esc(str(db.DB_CFG.get("port", 3306)))} / {esc(db.DB_NAME)}</dd></div>
      <div><dt>审核模型</dt><dd>Ollama · {esc(moderation.get_model())}</dd></div>
      <div><dt>当前全站主题</dt><dd>{esc(s.get("active_theme", "deepspace"))}</dd></div>
      <div><dt>今日脉冲目录</dt><dd>{esc(str(webui.PULSE_DIR))}</dd></div>
      <div><dt>上传目录</dt><dd>{esc(str(media.UPLOADS))}</dd></div>
    </dl>
    <div class="sys-actions"><a class="btn ghost sm" href="/pulse" target="_blank">打开今日脉冲</a><a class="btn ghost sm" href="/themes">主题管理</a><a class="btn ghost sm" href="/plugins">插件管理</a></div>
    <p class="muted small">站点配置文件：<code>config.json</code>（数据库密码、Ollama 地址等敏感信息保存在其中，不会进入 Git）。</p>
  </section>
</div>'''
        self._html(webui.layout(title="站点设置", body=body, user=self.user, query=self.query, active="admin"))

    def _post_admin_settings(self):
        if not self._admin_guard():
            return
        site_name = self._get("site_name").strip()[:30]
        if not site_name:
            return self._redirect("/admin/settings", err="站点名称不能为空")
        banner = self._get("site_tagline").strip()[:120]
        desc = self._get("site_description").strip()[:300]
        keywords = self._get("site_keywords").strip()[:200]
        footer = self._get("footer_text").strip()[:120]
        try:
            per = max(3, min(30, int(self._get("posts_per_page", "9") or 9)))
        except ValueError:
            per = 9
        for k, v in (("site_name", site_name), ("site_tagline", banner), ("site_description", desc), ("site_keywords", keywords),
                     ("footer_text", footer), ("posts_per_page", str(per)),
                     ("allow_register", "1" if self._get("allow_register", "0") == "1" else "0"),
                     ("allow_comment", "1" if self._get("allow_comment", "0") == "1" else "0"),
                     ("comment_need_review", "1" if self._get("comment_need_review", "0") == "1" else "0"),
                     ("human_verify_enabled", "1" if self._get("human_verify_enabled", "0") == "1" else "0")):
            db.save_setting(k, v)
        # 审核模型与提示词（站长可配）
        custom_model = self._get("moderation_model_custom").strip()
        picked_model = self._get("moderation_model").strip()
        model_val = custom_model or picked_model
        if re.fullmatch(r"[A-Za-z0-9_.:/\-]{1,120}", model_val or ""):
            db.save_setting("moderation_model", model_val)
        for key, limit in (("moderation_prompt", 4000), ("moderation_comment_prompt", 4000)):
            val = self._get(key).strip()
            if len(val) > limit:
                val = val[:limit]
            db.save_setting(key, val)
        try:
            mt = max(30, min(600, int(self._get("moderation_timeout", "240") or 240)))
        except Exception:
            mt = 240
        db.save_setting("moderation_timeout", str(mt))
        return self._redirect("/admin/settings", msg="站点设置已保存，全站立即生效")