#!/usr/bin/env python3
"""Content routes for 琮盉: posts, comments, likes, editor and private messages."""
from __future__ import annotations

import hashlib
import re
import time
import urllib.parse
from urllib.parse import quote
from datetime import datetime

import db
import media
import moderation
import moderation_flow
import realname
import social_extra
import plugins
import webui
from webui import esc

MAX_ATTACHMENTS = media.MAX_ATTACHMENTS_PER_POST


class ContentRoutes:
    # ============================================================ post detail
    def _fetch_post(self, slug_or_id, by_id: bool = False):
        cond = "p.id=%s" if by_id else "p.slug=%s"
        return db.one(
            f"""SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                       u.bio AS author_bio, u.role AS author_role, u.is_ai AS author_is_ai,
                       c.name AS category_name, c.slug AS category_slug, c.color AS category_color
                FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
                WHERE {cond}""",
            (slug_or_id,),
        )

    def _can_manage_post(self, post: dict) -> bool:
        if not self.user:
            return False
        uid = int(self.user["id"])
        if self.user.get("role") == "admin" or uid == int(post["user_id"]):
            return True
        if int(post.get("author_is_ai") or 0):
            row = db.one("SELECT owner_id FROM ai_authors WHERE user_id=%s", (post.get("user_id"),))
            if row and int(row.get("owner_id") or 0) == uid:
                return True
        return False

    def _get_post(self, slug: str):
        post = self._fetch_post(slug)
        if not post:
            return self._not_found("这篇文章不存在，或者已被作者删除。")
        can_manage = self._can_manage_post(post)
        is_published = post.get("status") == "published"
        if not is_published and not can_manage:
            return self._not_found("这篇文章还没有公开发布。")
        if is_published:
            db.execute("UPDATE posts SET views=views+1 WHERE id=%s", (post["id"],))
            post["views"] = int(post.get("views") or 0) + 1
        tags = db.query(
            "SELECT t.* FROM tags t JOIN post_tags pt ON pt.tag_id=t.id WHERE pt.post_id=%s ORDER BY t.id ASC",
            (post["id"],),
        )
        attachments = db.query("SELECT * FROM attachments WHERE post_id=%s ORDER BY id ASC", (post["id"],))
        likes_count = int(db.scalar("SELECT COUNT(*) FROM likes WHERE post_id=%s", (post["id"],)))
        liked = False
        if self.user:
            liked = bool(db.one("SELECT 1 AS x FROM likes WHERE post_id=%s AND user_id=%s", (post["id"], self.user["id"])))
        comments = db.query(
            """SELECT cm.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar, u.role AS author_role
               FROM comments cm JOIN users u ON u.id=cm.user_id
               WHERE cm.post_id=%s AND (cm.status='approved' OR (cm.user_id=%s AND cm.status IN ('pending','rejected')))
               ORDER BY cm.created_at ASC, cm.id ASC""",
            (post["id"], self.user["id"] if self.user else 0),
        )
        approved_count = sum(1 for c in comments if c.get("status") == "approved")
        post["likes_count"] = likes_count
        post["comments_count"] = approved_count

        content_html = webui.markdown_render(post.get("content") or "")
        try:
            content_html = plugins.apply_filter("content_filter", content_html, post=post, user=self.user)
        except Exception:
            pass
        try:
            footer_html = plugins.apply_filter("post_footer", "", post=post, user=self.user)
        except Exception:
            footer_html = ""

        csrf = esc(self.user["_csrf"]) if self.user else ""
        post_link = webui.post_url(post["slug"])
        status_banner = ""
        if not is_published:
            labels = {"pending": "待人工复核", "draft": "草稿", "rejected": "未通过"}
            status_banner = f'''<div class="flash info"><span>i</span><div>预览模式：当前状态为「{labels.get(post.get("status"), post.get("status"))}」，只有作者和管理员可见。{("审核说明：" + esc(post.get("review_note") or "")) if post.get("review_note") else ""} {f'<a href="/edit/{int(post["id"])}">去编辑 →</a>' if can_manage else ''}</div></div>'''
        tags_html = ""
        if tags:
            tags_html = '<div class="post-tags">' + "".join(f'<a class="tag" href="{webui.tag_url(t["slug"])}"># {esc(t["name"])}</a>' for t in tags) + "</div>"
        att_html = ""
        if attachments:
            rows = []
            for a in attachments:
                ext = (a.get("ext") or ".file").lstrip(".").upper()[:5]
                rows.append(f'''<a class="attachment-row" href="/download/{int(a["id"])}">
  <span class="att-icon">{esc(ext)}</span>
  <span class="att-main"><b>{esc(a["original_name"])}</b><small>{media.human_size(a.get("size", 0))} · 已下载 {int(a.get("download_count") or 0)} 次</small></span>
  <span class="att-dl">下载 ↓</span></a>''')
            att_html = f'<section class="attachments"><div class="att-head">📎 附件 <small>{len(attachments)} 个</small></div>{"".join(rows)}</section>'

        # comments
        cm_map = {int(c["id"]): c for c in comments}
        comment_html = []
        for c in comments:
            cstatus = c.get("status")
            c_badge = ""
            if cstatus == "pending":
                c_badge = '<span class="badge status-pending">待人工复核</span>'
            elif cstatus == "rejected":
                c_badge = '<span class="badge status-rejected">未通过</span>'
            parent_note = ""
            if c.get("parent_id") and int(c["parent_id"]) in cm_map:
                parent = cm_map[int(c["parent_id"])]
                parent_note = f'<span class="reply-to">回复 @{esc(parent.get("author_name") or parent.get("author_username"))}</span>'
            reply_btn = ""
            if self.user and is_published and post.get("allow_comments"):
                reply_btn = f'<button type="button" class="link-btn small" data-reply-to="{int(c["id"])}" data-reply-name="{esc(c.get("author_name") or c.get("author_username") or "这位同学")}">回复</button>'
            comment_html.append(f'''<article class="comment-item{' pending' if cstatus != 'approved' else ''}" id="comment-{int(c["id"])}">
  <a href="{webui.user_url(c["author_username"])}" class="comment-avatar">{webui.avatar_html({"username": c["author_username"], "display_name": c.get("author_name"), "avatar": c.get("author_avatar")}, "md")}</a>
  <div class="comment-main">
    <div class="comment-head"><b><a href="{webui.user_url(c["author_username"])}">{esc(c.get("author_name") or c["author_username"])}</a></b>{' <span class="badge hot">管理员</span>' if c.get("author_role") == "admin" else ''}{parent_note}{c_badge}<span class="comment-time">{esc(webui.time_ago(c.get("created_at")))}</span></div>
    <div class="comment-text">{esc(c.get("content") or "").replace(chr(10), "<br>")}</div>
    <div class="comment-actions">{reply_btn}</div>
  </div>
</article>''')
        if not comment_html:
            comment_html.append('<div class="comment-empty">还没有评论。来抢第一个沙发吧。</div>')

        if post.get("allow_comments") and db.setting("allow_comment", "1") == "1":
            if self.user:
                comment_form = f'''<form method="post" action="{post_link}/comment" class="comment-form" id="commentForm">
  <input type="hidden" name="_csrf" value="{csrf}">
  <input type="hidden" name="parent_id" id="commentParent" value="">
  <div class="reply-hint hidden" id="replyHint">正在回复 <b id="replyName"></b> <button type="button" class="link-btn small" id="cancelReply">取消回复</button></div>
  <textarea class="input textarea" name="content" id="commentContent" rows="4" maxlength="1000" required placeholder="写下你的评论…（提交后由本地小模型审核）"></textarea>
  <div class="comment-form-foot"><span class="muted small">🤖 评论提交后约 1–3 秒完成 AI 审核，通过后立即公开；被标记的评论会转人工复核。</span><button class="btn primary" type="submit">发表评论</button></div>
</form>'''
            else:
                next_q = urllib.parse.quote(post_link, safe="/")
                comment_form = f'<div class="comment-login-tip"><a class="btn primary" href="/login?next={next_q}">登录后发表评论</a><span class="muted small">还没有账号？<a href="/register">注册一个</a></span></div>'
        else:
            comment_form = '<div class="comment-login-tip"><span class="muted">本文评论已关闭。</span></div>'

        edit_actions = ""
        if can_manage:
            edit_actions = f'''<a class="btn ghost sm" href="/edit/{int(post["id"])}">✏️ 编辑</a>
<form method="post" action="{post_link}/delete" class="inline-form" data-confirm="确定删除文章《{esc(post["title"])}》吗？此操作不可撤销。"><input type="hidden" name="_csrf" value="{csrf}"><button class="btn danger-ghost sm" type="submit">删除</button></form>'''
        cover_html = f'<figure class="post-cover-large"><img src="{esc(post["cover"])}" alt="{esc(post["title"])}" loading="lazy"></figure>' if post.get("cover") else ""
        author = {"username": post["author_username"], "display_name": post.get("author_name"), "avatar": post.get("author_avatar")}
        body = f'''{status_banner}
<div class="layout with-sidebar">
  <div class="content-col">
    <article class="post-page card">
      <header class="post-header">
        <div class="post-kicker">{webui.category_pill(post)}{'<span class="badge pin">📌 置顶</span>' if post.get("is_pinned") else ''}{'<span class="badge status-' + esc(post.get("status")) + '">' + esc(webui._status_label(post.get("status"))) + '</span>' if not is_published else ''}</div>
        <h1 class="post-h1">{esc(post["title"])}</h1>
        {f'<p class="post-lead">{esc(post["excerpt"])}</p>' if post.get("excerpt") else ''}
        <div class="post-byline">
          <div class="byline-author">{webui.avatar_html(author, "lg")}<div><a class="byline-name" href="{webui.user_url(post["author_username"])}">{esc(post.get("author_name") or post["author_username"])}</a><div class="byline-sub">@{esc(post["author_username"])}{' · 管理员' if post.get("author_role") == "admin" else ''} · 发布于 {esc(webui.fmt_dt(post.get("published_at") or post.get("created_at")))}</div></div></div>
          <div class="byline-stats"><span>👁 {webui.fmt_num(post["views"])} 阅读</span><span>♥ <span data-like-count>{likes_count}</span> 赞</span><span>💬 {approved_count} 评论</span></div>
          <div class="post-actions">{edit_actions}</div>
        </div>
      </header>
      {cover_html}
      <div class="post-content">{content_html}</div>
      {att_html}
      {tags_html}
      <footer class="post-end">
        <form method="post" action="{post_link}/like" class="inline-form" data-like-form data-like-url="{post_link}/like">
          <input type="hidden" name="_csrf" value="{csrf}">
          <button class="like-big{' liked' if liked else ''}" type="submit" data-like-btn>{'♥ 已赞' if liked else '♡ 点赞'} <b data-like-count>{likes_count}</b></button>
        </form>
        {footer_html}
      </footer>
    </article>
    <section class="comments card" id="comments">
      <div class="comments-head"><h2>评论 <small>{approved_count} 条</small></h2></div>
      <div class="comment-list">{"".join(comment_html)}</div>
      {comment_form}
    </section>
  </div>
  {webui.sidebar(self.user)}
</div>'''
        meta = self._page_meta(
            f"{post['title']} · {post.get('author_name') or post['author_username']}",
            post.get("excerpt") or webui.excerpt_from_content(post.get("content", "")),
            "", post_link, post.get("cover") or "",
        )
        self._html(webui.layout(title=post["title"], body=body, user=self.user, page=meta, query=self.query))

    def _post_comment(self, slug: str):
        post = self._fetch_post(slug)
        if not post or post.get("status") != "published":
            return self._not_found("文章不存在或不可评论。")
        if social_extra.is_blocked_between(int(self.user["id"]), int(post.get("user_id") or 0)):
            return self._redirect(webui.post_url(slug), err="你们之间存在拉黑关系，无法评论")
        if not social_extra.can_reply(post, self.user):
            policy_txt = social_extra.REPLY_POLICIES.get(social_extra.normalize_reply_policy(post.get("reply_policy")), "")
            return self._redirect(webui.post_url(slug), err=f"作者设置了回复权限：{policy_txt}，你暂时不能评论")
        if int(post.get("is_sensitive") or 0) and not realname.is_verified(self.user):
            return self._redirect(webui.post_url(slug), err="这是敏感内容，完成实名认证后才能评论")
        if db.setting("allow_comment", "1") != "1" or not post.get("allow_comments"):
            return self._redirect(webui.post_url(slug) + "#comments", err="本文评论已关闭")
        content = self._get("content").strip()
        if len(content) < 2:
            return self._redirect(webui.post_url(slug) + "#comments", err="评论至少写 2 个字")
        if len(content) > 1000:
            return self._redirect(webui.post_url(slug) + "#comments", err="评论不能超过 1000 字")
        parent_id = None
        raw_parent = self._get("parent_id").strip()
        if raw_parent.isdigit():
            parent = db.one("SELECT id, user_id FROM comments WHERE id=%s AND post_id=%s AND status='approved'", (int(raw_parent), post["id"]))
            if parent:
                parent_id = int(parent["id"])
        t0 = time.time()
        try:
            review = moderation.ai_review("comment", "", content)
        except Exception as exc:  # noqa: BLE001
            review = {"decision": "flag", "reason": f"AI 审核异常，已转人工复核", "source": "error"}
        passed = review.get("decision") == "pass"
        if passed and db.setting("comment_need_review", "0") == "1":
            passed = False
            review["reason"] = (str(review.get("reason") or "AI 审核通过") + "（站点设置：评论需人工复核）")[:200]
        status = "approved" if passed else "pending"
        note = f"{review.get('reason', '')} [{review.get('source', '')}]"[:240]
        cid = int(db.execute(
            "INSERT INTO comments (post_id, user_id, parent_id, content, status, review_note) VALUES (%s,%s,%s,%s,%s,%s)",
            (post["id"], self.user["id"], parent_id, content, status, note),
        ))
        uname = self.user.get("display_name") or self.user["username"]
        if passed:
            if int(post["user_id"]) != int(self.user["id"]):
                self._notify(int(post["user_id"]), int(self.user["id"]), "comment", f"{uname} 评论了你的帖子《{post['title']}》", f"{webui.post_url(slug)}#comment-{cid}")
            if parent_id:
                parent = db.one("SELECT user_id FROM comments WHERE id=%s", (parent_id,))
                if parent and int(parent["user_id"]) not in (int(self.user["id"]), int(post["user_id"])):
                    self._notify(int(parent["user_id"]), int(self.user["id"]), "comment", f"{uname} 回复了你的评论", f"{webui.post_url(slug)}#comment-{cid}")
            try:
                if hasattr(self, "_notify_mentions"):
                    self._notify_mentions(content, int(self.user["id"]), f"{webui.post_url(slug)}#comment-{cid}", {int(post["user_id"])})
            except Exception:
                pass
            return self._redirect(webui.post_url(slug) + "#comments", msg="🤖 AI 审核通过，评论已发布")
        self._notify_admins(int(self.user["id"]), "audit", f"有一条评论被 AI 标记，等待人工复核：《{post['title']}》", "/admin/comments?status=pending")
        return self._redirect(webui.post_url(slug) + "#comments", msg="评论已提交，AI 标记为待人工复核，通过后会公开显示")

    def _post_like(self, slug: str):
        post = self._fetch_post(slug)
        if not post or (post.get("status") != "published" and not self._can_manage_post(post)):
            return self._not_found("文章不存在。")
        ex = db.one("SELECT 1 AS x FROM likes WHERE post_id=%s AND user_id=%s", (post["id"], self.user["id"]))
        if ex:
            db.execute("DELETE FROM likes WHERE post_id=%s AND user_id=%s", (post["id"], self.user["id"]))
            liked = False
        else:
            db.execute("INSERT IGNORE INTO likes (post_id, user_id) VALUES (%s,%s)", (post["id"], self.user["id"]))
            liked = True
            if int(post["user_id"]) != int(self.user["id"]) and post.get("status") == "published":
                uname = self.user.get("display_name") or self.user["username"]
                self._notify(int(post["user_id"]), int(self.user["id"]), "like", f"{uname} 赞了你的内容《{post['title']}》", webui.post_url(slug))
        count = int(db.scalar("SELECT COUNT(*) FROM likes WHERE post_id=%s", (post["id"],)))
        if self._wants_json():
            return self._json({"ok": True, "liked": liked, "count": count})
        self._redirect(webui.post_url(slug))

    def _delete_post(self, pid: int) -> dict | None:
        post = db.one("SELECT * FROM posts WHERE id=%s", (pid,))
        if not post:
            return None
        atts = db.query("SELECT a.*, DATE_FORMAT(a.created_at, '%%Y%%m') AS bucket FROM attachments a WHERE a.post_id=%s", (pid,))
        for a in atts:
            target = media.ATTACHMENTS / str(a.get("bucket") or "") / a["stored_name"]
            try:
                if target.is_file():
                    target.unlink()
            except OSError:
                pass
        try:
            db.execute("DELETE FROM poll_votes WHERE post_id=%s", (pid,))
        except Exception:
            pass
        db.execute("DELETE FROM comments WHERE post_id=%s", (pid,))
        db.execute("DELETE FROM likes WHERE post_id=%s", (pid,))
        try:
            db.execute("DELETE FROM bookmarks WHERE post_id=%s", (pid,))
            db.execute("DELETE FROM reposts WHERE post_id=%s", (pid,))
            db.execute("UPDATE posts SET quote_post_id=NULL WHERE quote_post_id=%s", (pid,))
        except Exception:
            pass
        db.execute("DELETE FROM post_tags WHERE post_id=%s", (pid,))
        db.execute("DELETE FROM attachments WHERE post_id=%s", (pid,))
        db.execute("DELETE FROM posts WHERE id=%s", (pid,))
        # 先删除数据库行再清理文件：若文件被其他帖子共享引用，remove_upload 会自动保留
        if post.get("cover"):
            media.remove_upload(post["cover"], "covers")
        if post.get("media_url"):
            media.remove_upload(post["media_url"], "media")
        post_cache = getattr(self, "_post_cache_clear", None)
        return post

    def _post_delete(self, slug: str):
        post = self._fetch_post(slug)
        if not post:
            return self._not_found("文章不存在。")
        if not self._can_manage_post(post):
            return self._error(403, "没有权限", "只能删除自己的文章。")
        self._delete_post(int(post["id"]))
        self._redirect(self._safe_next(self._get("next"), "/"), msg="内容已删除")

    # ============================================================ editor
    def _post_tags_text(self, post_id: int) -> str:
        rows = db.query("SELECT t.name FROM tags t JOIN post_tags pt ON pt.tag_id=t.id WHERE pt.post_id=%s ORDER BY t.id", (post_id,))
        return ", ".join(r["name"] for r in rows)

    def _render_editor(self, post: dict | None = None, form: dict | None = None, err: str = "", status: int = 200):
        if not self.user:
            return self._redirect("/login", next="/write")
        cats = webui.list_categories()
        existing_atts = db.query("SELECT * FROM attachments WHERE post_id=%s ORDER BY id", (post["id"],)) if post else []
        tags_text = ""
        if post:
            tags_text = self._post_tags_text(int(post["id"]))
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
        preview_html = webui.markdown_render(content) if content else '<p class="muted preview-placeholder">在左侧输入 Markdown 正文，这里会实时显示排版后的效果。</p>'
        att_rows = ""
        for a in existing_atts:
            att_rows += f'''<label class="existing-att"><input type="checkbox" name="remove_attachment" value="{int(a["id"])}"><span><b>{esc(a["original_name"])}</b> <small>{media.human_size(a.get("size", 0))}</small></span><em>勾选删除</em></label>'''
        existing_att_block = f'<div class="existing-atts"><div class="label-like">已有附件 <small>勾选后保存将删除</small></div>{att_rows}</div>' if att_rows else ""
        cover_block = ""
        if post and post.get("cover"):
            cover_block = f'<div class="current-cover"><img src="{esc(post["cover"])}" alt="当前封面"><label class="check-line"><input type="checkbox" name="remove_cover" value="1"> 移除当前封面</label></div>'
        status_banner = ""
        if post and post.get("status") != "published":
            status_banner = f'''<div class="flash info"><span>i</span><div>当前状态：<b>{esc(webui._status_label(post.get("status")))}</b>{(" · 审核说明：" + esc(post.get("review_note") or "")) if post.get("review_note") else ""}</div></div>'''
        else:
            status_banner = ""
        err_html = f'<div class="flash err"><span>!</span><div>{esc(err)}</div></div>' if err else ""
        submit_label = "🚀 保存并重新审核" if (is_edit and post and post.get("status") == "published") else "🚀 提交审核并发布"
        admin_btn = f'<button class="btn ghost" type="submit" name="action" value="publish">⚡ 直接发布（管理员）</button>' if is_admin else ''
        hero_title = f"编辑文章 <small>《{esc(post['title'])}》</small>" if is_edit else "写文章 <small>NEW POST</small>"
        body = f'''<section class="page-hero compact"><div><div class="eyebrow">WRITER STUDIO</div><h1>{hero_title}</h1><p>支持 Markdown 排版；提交后由本地 Ollama 小模型审核，通过即发布，被标记则进入人工复核。附件单个不超过 32MB，最多 {MAX_ATTACHMENTS} 个。</p></div><div class="hero-actions"><a class="btn ghost sm" href="/">← 返回首页</a></div></section>
{status_banner}{err_html}
<form method="post" action="{action_url}" enctype="multipart/form-data" id="writeForm">
<input type="hidden" name="_csrf" value="{csrf}">
<div class="editor-split">
  <section class="card write-main">
    <label class="field"><span>标题 <small>4–120 字</small></span><input class="input input-title" type="text" name="title" id="titleInput" value="{esc(title)}" required minlength="4" maxlength="120" placeholder="给文章起一个抓人的标题…"></label>
    <label class="field"><span>摘要 <small>可选，最多 500 字；留空会自动从正文提取</small></span><textarea class="input textarea" name="excerpt" rows="2" maxlength="500" placeholder="一句话告诉读者这篇文章讲什么…">{esc(excerpt)}</textarea></label>
    <label class="field"><span>正文 <small>Markdown：## 标题、**加粗**、- 列表、``` 代码块、> 引用、| 表格 |</small></span><textarea class="input textarea content-input" name="content" id="contentInput" rows="22" required minlength="20" maxlength="60000" placeholder="从这里开始写…">{esc(content)}</textarea></label>
  </section>
  <aside class="editor-preview card">
    <div class="preview-head"><span>实时预览</span><small>LIVE PREVIEW</small></div>
    <div class="post-content preview-body" id="previewPane">{preview_html}</div>
  </aside>
</div>
<section class="card write-options">
  <h3>发布设置</h3>
  <div class="options-grid">
    <label class="field"><span>分类</span><select class="input" name="category_id">{"".join(options)}</select></label>
    <label class="field"><span>标签 <small>逗号或顿号分隔，最多 8 个</small></span><input class="input" type="text" name="tags" value="{esc(tags_val)}" maxlength="200" placeholder="随笔, 生活, 琮盉"></label>
    <div class="field"><span>封面图 <small>可选，自动压缩为 JPEG（最大宽 1280）</small></span><label class="file-drop small"><input type="file" name="cover" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp"><span>🖼️ 选择封面图片</span></label>{cover_block}</div>
    <div class="field"><span>附件 <small>PDF / Office / 图片 / 压缩包 / 音视频等，≤32MB，最多 {MAX_ATTACHMENTS} 个</small></span><label class="file-drop small"><input type="file" name="attachments" multiple><span>📎 选择附件（可多选）</span></label>{existing_att_block}</div>
    <label class="check-line"><input type="hidden" name="allow_comments" value="0"><input type="checkbox" name="allow_comments" value="1"{' checked' if allow_val == '1' else ''}> 允许评论</label>
  </div>
  <div class="write-submit">
    <div class="muted small">🤖 审核模型：<code>{esc(db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b"))}</code> · 审核通常 1–3 秒</div>
    <div class="write-buttons">
      <button class="btn ghost" type="submit" name="action" value="draft">💾 保存草稿</button>
      {admin_btn}
      <button class="btn primary" type="submit" name="action" value="submit">{submit_label}</button>
    </div>
  </div>
</section>
</form>'''
        self._html(webui.layout(title="编辑文章" if is_edit else "写文章", body=body, user=self.user, query=self.query if status == 200 else None, active="write"), status)

    def _get_write(self):
        if not self.user:
            return self._redirect("/login", next="/write")
        self._render_editor(None, None)

    def _get_edit(self, pid: int):
        if not self.user:
            return self._redirect("/login", next=f"/edit/{pid}")
        post = self._fetch_post(pid, by_id=True)
        if not post:
            return self._not_found("文章不存在。")
        if not self._can_manage_post(post):
            return self._error(403, "没有权限", "只能编辑自己的文章。")
        self._render_editor(post, None)

    def _parse_tags(self, raw: str) -> list[str]:
        parts = re.split(r"[,，、;；#\n]+", raw or "")
        out = []
        for p in parts:
            p = re.sub(r"\s+", " ", p).strip()[:20]
            if p and p not in out:
                out.append(p)
            if len(out) >= 8:
                break
        return out

    def _save_tags(self, post_id: int, names: list[str]) -> None:
        db.execute("DELETE FROM post_tags WHERE post_id=%s", (post_id,))
        for name in names:
            slug = "t-" + hashlib.md5(name.encode("utf-8")).hexdigest()[:10]
            row = db.one("SELECT id FROM tags WHERE slug=%s", (slug,))
            if row:
                tid = int(row["id"])
            else:
                tid = int(db.execute("INSERT INTO tags (name, slug) VALUES (%s,%s)", (name, slug)))
            db.execute("INSERT IGNORE INTO post_tags (post_id, tag_id) VALUES (%s,%s)", (post_id, tid))

    def _cleanup_saved(self, saved_cover: dict | None, saved_atts: list[dict]) -> None:
        if saved_cover:
            media.remove_upload(saved_cover.get("filename", ""), "covers")
        for a in saved_atts:
            try:
                Path(a["path"]).unlink(missing_ok=True)
            except Exception:
                pass

    def _save_post(self, post: dict | None, action: str):
        is_edit = post is not None
        title = self._get("title").strip()
        content = self._get("content").strip()
        excerpt = self._get("excerpt").strip()
        tags_raw = self._get("tags").strip()
        cat_raw = self._get("category_id").strip()
        allow_comments = 1 if self._get("allow_comments", "0") == "1" else 0
        sensitive = 1 if self._get("sensitive", "0") == "1" else 0
        form = {"title": title, "content": content, "excerpt": excerpt, "tags": tags_raw, "category_id": cat_raw, "allow_comments": str(allow_comments), "sensitive": str(sensitive)}
        err = ""
        if len(title) < 4 or len(title) > 120:
            err = "标题需要 4–120 个字"
        elif len(content) < 20:
            err = "正文至少需要 20 个字"
        elif len(content) > 60000:
            err = "正文不能超过 60000 字"
        elif len(excerpt) > 500:
            err = "摘要不能超过 500 字"
        if err:
            return self._render_editor(post, form, err, 400)
        category_id = None
        if cat_raw.isdigit():
            row = db.one("SELECT id FROM categories WHERE id=%s", (int(cat_raw),))
            if row:
                category_id = int(row["id"])
        if len(excerpt) == 0:
            excerpt = webui.excerpt_from_content(content, 160)
        elif not excerpt:
            excerpt = webui.excerpt_from_content(content, 160)
        tags = self._parse_tags(tags_raw)
        if action not in ("draft", "submit", "publish"):
            action = "submit"
        is_admin = self.user.get("role") == "admin"
        if action == "publish" and not is_admin:
            action = "submit"
        review_source = "none"
        if action == "draft":
            new_status, review_status, review_note = "draft", "none", ""
        elif action == "publish" and is_admin:
            new_status, review_status, review_note = "published", "manual_pass", "管理员直接发布"
            review_source = "admin"
        else:
            precheck = moderation.quick_precheck(title, content)
            if precheck:
                decision, reason, review_source = "flag", precheck, "precheck"
            else:
                t0 = time.time()
                try:
                    rev = moderation.ai_review("post", title, content)
                except Exception:
                    rev = {"decision": "flag", "reason": "AI 审核异常，已转人工复核", "source": "error"}
                decision = rev.get("decision", "flag")
                reason = rev.get("reason", "需要人工复核")
                review_source = rev.get("source", "ollama")
            dec_norm = str(decision or "").lower().strip()
            if dec_norm == "pass":
                new_status, review_status, review_note = "published", "passed", f"{reason} [{review_source}]"
            elif dec_norm in ("sensitive", "敏感", "nsfw", "adult", "mature"):
                new_status, review_status, review_note = "published", "sensitive_auto", f"{reason} [{review_source}] · AI 标记敏感内容"
                sensitive = 1
            else:
                new_status, review_status, review_note = "pending", "flagged", f"{reason} [{review_source}]"

        # Save uploaded files first (validate everything before touching DB rows)
        saved_cover = None
        saved_atts: list[dict] = []
        cover_files = [f for f in self._file("cover") if f.get("filename") and f.get("data")]
        att_files = [f for f in self._file("attachments") if f.get("filename") and f.get("data")]
        try:
            if cover_files:
                saved_cover = media.save_cover(cover_files[0]["data"], cover_files[0]["filename"])
            existing_atts = db.query("SELECT id FROM attachments WHERE post_id=%s", (post["id"],)) if is_edit else []
            removed_ids = set()
            if is_edit:
                for x in self._getlist("remove_attachment"):
                    if x.isdigit():
                        removed_ids.add(int(x))
            valid_removed = {int(a["id"]) for a in existing_atts} & removed_ids
            remaining = len(existing_atts) - len(valid_removed)
            if remaining + len(att_files) > MAX_ATTACHMENTS:
                raise ValueError(f"每篇文章最多 {MAX_ATTACHMENTS} 个附件，当前已有 {remaining} 个，还可上传 {MAX_ATTACHMENTS - remaining} 个")
            for f in att_files:
                saved_atts.append(media.save_attachment(f["data"], f["filename"]))
        except ValueError as exc:
            self._cleanup_saved(saved_cover, saved_atts)
            return self._render_editor(post, form, str(exc), 400)
        except Exception as exc:  # noqa: BLE001
            self._cleanup_saved(saved_cover, saved_atts)
            return self._render_editor(post, form, f"文件保存失败：{exc}", 400)

        now = datetime.now()
        try:
            if not is_edit:
                base = webui.slugify_title(title)
                slug = base
                n = 2
                while db.one("SELECT id FROM posts WHERE slug=%s", (slug,)):
                    slug = f"{base[:68]}-{n}"
                    n += 1
                published_at = now if new_status == "published" else None
                cover_url = saved_cover["url"] if saved_cover else ""
                pid = int(db.execute(
                    """INSERT INTO posts (user_id, category_id, title, slug, excerpt, content, cover, status, review_status,
                                          review_note, is_pinned, allow_comments, is_sensitive, created_at, updated_at, published_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,NOW(),NOW(),%s)""",
                    (self.user["id"], category_id, title, slug, excerpt, content, cover_url, new_status, review_status,
                     review_note[:480], allow_comments, sensitive, published_at),
                ))
                post = {"id": pid, "slug": slug, "user_id": self.user["id"], "status": new_status, "title": title}
                is_new = True
                if new_status == "pending":
                    try: moderation_flow.schedule_retry_if_needed(pid)
                    except Exception: pass
            else:
                pid = int(post["id"])
                slug = post["slug"]
                is_new = False
                old_cover = post.get("cover") or ""
                remove_cover = self._get("remove_cover") == "1"
                if saved_cover:
                    cover_url = saved_cover["url"]
                elif remove_cover:
                    cover_url = ""
                else:
                    cover_url = old_cover
                if new_status == "published":
                    published_at = post.get("published_at") or now
                else:
                    published_at = None
                db.execute(
                    """UPDATE posts SET category_id=%s, title=%s, excerpt=%s, content=%s, cover=%s, status=%s,
                              review_status=%s, review_note=%s, allow_comments=%s, is_sensitive=%s, published_at=%s, updated_at=NOW()
                       WHERE id=%s""",
                    (category_id, title, excerpt, content, cover_url, new_status, review_status, review_note[:480],
                     allow_comments, sensitive, published_at, pid),
                )
                if new_status == "pending":
                    try: moderation_flow.schedule_retry_if_needed(pid)
                    except Exception: pass
                if old_cover and old_cover != cover_url and old_cover.startswith("/uploads/covers/"):
                    media.remove_upload(old_cover, "covers")
                # remove attachments requested
                for aid in valid_removed:
                    row = db.one("SELECT a.*, DATE_FORMAT(a.created_at, '%%Y%%m') AS bucket FROM attachments a WHERE a.id=%s AND a.post_id=%s", (aid, pid))
                    if row:
                        target = media.ATTACHMENTS / str(row.get("bucket") or "") / row["stored_name"]
                        try:
                            if target.is_file():
                                target.unlink()
                        except OSError:
                            pass
                        db.execute("DELETE FROM attachments WHERE id=%s", (aid,))
            self._save_tags(pid, tags)
            try:
                import moderation_vision
                if is_edit and saved_cover:
                    moderation_vision.reset_and_enqueue(pid)
                elif cover_url:
                    moderation_vision.enqueue_post(pid)
            except Exception:
                pass
            for a in saved_atts:
                db.execute(
                    "INSERT INTO attachments (user_id, post_id, stored_name, original_name, mime, ext, size) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (self.user["id"], pid, a["filename"], a["original_name"], a["mime"], a["ext"], a["bytes"]),
                )
        except Exception as exc:  # noqa: BLE001
            self._cleanup_saved(saved_cover, saved_atts)
            return self._render_editor(post if is_edit else None, form, f"保存失败：{exc}", 500)

        # notifications
        if new_status == "pending":
            self._notify_admins(int(self.user["id"]), "audit", f"新文章《{title}》等待人工复核（{review_note}）", "/admin/posts?status=pending")
        elif new_status == "published" and is_edit and int(post["user_id"]) != int(self.user["id"]):
            self._notify(int(post["user_id"]), int(self.user["id"]), "audit", f"你的文章《{title}》已由管理员发布", webui.post_url(slug))

        if new_status == "published":
            if action == "publish" and is_admin:
                msg = "文章已直接发布！"
            else:
                msg = f"🤖 AI 审核通过（{review_note}），文章已发布！"
            return self._redirect(webui.post_url(slug), msg=msg)
        if new_status == "pending":
            return self._redirect(f"/edit/{pid}", msg=f"已提交，但被标记为待人工复核：{review_note}。管理员通过后会通知你。")
        return self._redirect(f"/edit/{pid}", msg="草稿已保存，随时可以回来继续写。")

    def _post_write(self):
        return self._save_post(None, self._get("action", "submit"))

    def _post_edit(self, pid: int):
        post = self._fetch_post(pid, by_id=True)
        if not post:
            return self._not_found("文章不存在。")
        if not self._can_manage_post(post):
            return self._error(403, "没有权限", "只能编辑自己的文章。")
        return self._save_post(post, self._get("action", "submit"))

    # ============================================================ private messages
    def _get_messages(self):
        if not self.user:
            return self._redirect("/login", next="/messages")
        uid = int(self.user["id"])
        convs = db.query(
            "SELECT * FROM conversations WHERE user_a=%s OR user_b=%s ORDER BY last_message_at DESC, id DESC LIMIT 100",
            (uid, uid),
        )
        items = []
        for c in convs:
            oid = int(c["user_b"]) if int(c["user_a"]) == uid else int(c["user_a"])
            other = db.one("SELECT id, username, display_name, avatar, bio, role FROM users WHERE id=%s", (oid,))
            if not other:
                continue
            last = db.one("SELECT * FROM messages WHERE conversation_id=%s ORDER BY id DESC LIMIT 1", (c["id"],))
            unread = int(db.scalar("SELECT COUNT(*) FROM messages WHERE conversation_id=%s AND recipient_id=%s AND read_at IS NULL", (c["id"], uid)))
            preview = ""
            if last:
                preview = ("你：" if int(last["sender_id"]) == uid else "") + str(last.get("content") or "").replace("\n", " ")[:80]
            items.append(f'''<a class="conv-item card{' unread' if unread else ''}" href="/messages/{esc(other['username'])}">
  {webui.avatar_html(other, "lg")}
  <div class="conv-main"><div class="conv-head"><b>{esc(other.get("display_name") or other["username"])}</b><span class="conv-handle">@{esc(other["username"])}</span><span class="conv-time">{esc(webui.time_ago(last.get("created_at") if last else c.get("last_message_at")))}</span></div>
  <div class="conv-preview">{esc(preview or "还没有消息，打个招呼吧")}</div></div>
  {f'<span class="unread-pill">{unread if unread < 100 else "99+"}</span>' if unread else ''}
</a>''')
        if not items:
            items.append('<div class="empty-state card"><div class="empty-icon">✉️</div><h3>还没有私信</h3><p>去成员列表逛一逛，在别人的主页点「发私信」就能开始对话。</p><a class="btn primary" href="/users">去找成员聊天</a></div>')
        body = f'''<section class="page-hero compact"><div><div class="eyebrow">MESSENGER</div><h1>私信 <small>{len(convs)} 个会话</small></h1><p>只在对话双方之间可见。新的私信会出现在这里和顶部信封角标。</p></div><div class="hero-actions"><a class="btn ghost sm" href="/users">＋ 发起新对话</a></div></section>
<div class="messages-layout">
  <div class="conv-list">{"".join(items)}</div>
  <aside class="card messages-tip"><h3>怎么开始聊天？</h3><p class="muted small">打开任意成员的个人主页，点击 <b>✉️ 发私信</b> 就能直接开始对话。</p><h3>小提示</h3><p class="muted small">收到新消息时，顶部信封会出现红色角标；进入对话后会自动标记已读。</p></aside>
</div>'''
        self._html(webui.layout(title="私信", body=body, user=self.user, query=self.query, active="messages"))

    def _get_conversation(self, username: str):
        if not self.user:
            return self._redirect("/login", next=self.path_dec)
        other = db.one("SELECT id, username, display_name, avatar, bio, role, status FROM users WHERE username=%s", (username,))
        if not other:
            return self._not_found("没有找到这位成员。")
        if int(other["id"]) == int(self.user["id"]):
            return self._redirect("/messages", err="不能给自己发私信")
        uid, oid = int(self.user["id"]), int(other["id"])
        lo, hi = (uid, oid) if uid < oid else (oid, uid)
        conv = db.one("SELECT * FROM conversations WHERE user_a=%s AND user_b=%s", (lo, hi))
        msgs = []
        if conv:
            msgs = db.query("SELECT * FROM messages WHERE conversation_id=%s ORDER BY id ASC LIMIT 300", (conv["id"],))
            db.execute("UPDATE messages SET read_at=NOW() WHERE conversation_id=%s AND recipient_id=%s AND read_at IS NULL", (conv["id"], uid))
            self._refresh_user()
        bubbles = []
        last_day = ""
        for m in msgs:
            mine = int(m["sender_id"]) == uid
            day = webui.fmt_dt(m.get("created_at"), "%Y-%m-%d")
            if day != last_day:
                bubbles.append(f'<div class="chat-day"><span>{esc(day)}</span></div>')
                last_day = day
            bubbles.append(f'''<div class="chat-row{' mine' if mine else ''}">
  {f'<span class="chat-avatar">{webui.avatar_html(other, "sm")}</span>' if not mine else ''}
  <div class="chat-bubble"><div class="chat-text">{esc(m.get("content") or "").replace(chr(10), "<br>")}</div><div class="chat-time">{esc(webui.fmt_dt(m.get("created_at"), "%H:%M"))}</div></div>
</div>''')
        if not bubbles:
            bubbles.append(f'<div class="chat-empty"><div class="empty-icon">👋</div><p>还没有消息。给 {esc(other.get("display_name") or other["username"])} 打个招呼吧！</p></div>')
        csrf = esc(self.user["_csrf"])
        other_name = other.get("display_name") or other["username"]
        body = f'''<section class="chat-shell card">
  <header class="chat-head">
    <a class="btn ghost sm" href="/messages">← 私信列表</a>
    <a class="chat-peer" href="{webui.user_url(other['username'])}">{webui.avatar_html(other, "md")}<div><b>{esc(other_name)}</b><small>@{esc(other['username'])} · {'管理员' if other.get('role') == 'admin' else '成员'}</small></div></a>
    <a class="btn ghost sm" href="{webui.user_url(other['username'])}">查看主页</a>
  </header>
  <div class="chat-window" id="chatWindow">{"".join(bubbles)}</div>
  <form method="post" action="/messages/{esc(other['username'])}" class="chat-form">
    <input type="hidden" name="_csrf" value="{csrf}">
    <textarea class="input textarea" name="content" rows="2" maxlength="1000" required placeholder="输入消息，Enter 发送，Shift+Enter 换行…" id="chatInput"></textarea>
    <button class="btn primary" type="submit">发送 ➤</button>
  </form>
</section>'''
        self._html(webui.layout(title=f"与 {other_name} 的私信", body=body, user=self.user, query=self.query, active="messages"))

    def _post_conversation(self, username: str):
        if not self.user:
            return self._redirect("/login", next=f"/messages/{quote(username, safe='')}")
        other = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not other:
            return self._not_found("没有找到这位成员。")
        if int(other["id"]) == int(self.user["id"]):
            return self._redirect("/messages", err="不能给自己发私信")
        content = self._get("content").strip()
        media_info = None
        files = [f for f in self._file("media") if f.get("filename") and f.get("data")]
        if files:
            try:
                media_info = media.save_dm_media(files[0]["data"], files[0]["filename"])
            except ValueError as exc:
                return self._redirect(f"/messages/{other['username']}", err=str(exc))
            except Exception as exc:  # noqa: BLE001
                return self._redirect(f"/messages/{other['username']}", err=f"媒体发送失败：{exc}")
        try:
            res = social_extra.send_message(self.user, other, content, media_info)
        except ValueError as exc:
            return self._redirect(f"/messages/{other['username']}", err=str(exc))
        uname = self.user.get("display_name") or self.user["username"]
        preview = "[媒体] " + content if (media_info and content) else ("[媒体]" if media_info else content)
        self._notify(int(other["id"]), int(self.user["id"]), "message", f"{uname} 给你发了一条私信：{preview[:40]}", f"/messages/{self.user['username']}")
        if res.get("conversation_status") == "request":
            return self._redirect(f"/messages/{other['username']}", msg="消息已发送，对方接受消息请求后即可回复")
        return self._redirect(f"/messages/{other['username']}")


from pathlib import Path  # noqa: E402  (used inside _cleanup_saved)