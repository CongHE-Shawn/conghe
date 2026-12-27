#!/usr/bin/env python3
"""Site routes for 琮盉: home, auth, profiles, themes, plugins, listings and settings."""
from __future__ import annotations

import math
import re
import secrets
import shutil
import time
from pathlib import Path
from urllib.parse import urlencode

import auth as authlib
import db
import realname
import media
import plugins
import themes
import webui
from webui import esc, q1, qint


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class SiteRoutes:
    # ------------------------------------------------------------ static
    def _get_serve_static(self, rel: str):
        base = (webui.BASE_DIR / "static").resolve()
        target = (base / rel.lstrip("/")).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return self._not_found()
        if not target.is_file():
            return self._not_found()
        self._file_response(target, cache="no-cache")

    def _get_serve_upload(self, kind: str, rel: str):
        base = (media.UPLOADS / kind).resolve()
        target = (base / rel.lstrip("/")).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return self._not_found()
        allowed = (".jpg", ".jpeg", ".png", ".webp", ".gif")
        if kind in ("messages", "media"):
            allowed = allowed + (".mp4", ".webm")
        if not target.is_file() or target.suffix.lower() not in allowed:
            return self._not_found()
        self._file_response(target, cache="public, max-age=604800")

    def _get_serve_theme_asset(self, slug: str, rel: str):
        target = themes.theme_asset(slug, rel)
        if not target:
            return self._not_found()
        self._file_response(target, cache="no-cache")

    def _get_serve_release(self, name: str):
        import releases
        target = releases.file_path(name)
        if not target:
            return self._not_found()
        self._file_response(target, cache="public, max-age=300")

    def _get_download_page(self):
        import releases
        data = releases.load_all()
        andr = data.get("android") or {}
        desk = data.get("desktop") or {}
        def fmt_size(n):
            try:
                n = int(n or 0)
            except Exception:
                n = 0
            if n >= 1024 * 1024:
                return f"{n / 1024 / 1024:.1f} MB"
            return f"{max(1, n // 1024)} KB"
        def notes_html(txt):
            lines = [re.sub(r"^[-*·]\s*", "", x).strip() for x in str(txt or "").splitlines() if x.strip()]
            return "".join(f"<li>{esc(x)}</li>" for x in lines) if lines else "<li>自动检查更新、下载并安装。</li>"
        def card(title, icon, m, desc, extra_btn="", primary_url=None, primary_label=None, alt_btn_url=None, alt_btn_label=None):
            if not m:
                return f'''<section class="dl-card"><div class="dl-head"><span class="dl-icon">{icon}</span><div><h2>{esc(title)}</h2><p>{esc(desc)}</p></div></div><div class="dl-empty">还没有发布可用版本，请稍后再来看。</div></section>'''
            ver = esc(m.get("version_name") or "")
            code = int(m.get("version_code") or 0)
            url = esc(m.get("url") or "#")
            sha = esc(m.get("sha256") or "")
            pub = esc(m.get("published_at") or "")
            alt = alt_btn_url if alt_btn_url is not None else (m.get("alt_url") or "")
            alt_btn = f'''<a class="x-btn ghost" href="{esc(alt)}" download>{esc(alt_btn_label or m.get("alt_label") or "备用下载")}</a>''' if alt else ""
            dl_url = esc(primary_url or url)
            dl_label = esc(primary_label or ("下载 " + title + " v" + ver))
            return f'''<section class="dl-card">
  <div class="dl-head"><span class="dl-icon">{icon}</span><div><h2>{esc(title)}</h2><p>{esc(desc)}</p></div></div>
  <div class="dl-ver"><span class="dl-v">v{ver}</span><span class="dl-meta">构建 {code} · {fmt_size(m.get("size"))} · {pub}</span></div>
  <ul class="dl-notes">{notes_html(m.get("notes"))}</ul>
  <div class="dl-actions"><a class="x-btn primary" href="{dl_url}" download>{dl_label}</a>{alt_btn}</div>
  <div class="dl-sha">SHA-256：<code>{sha}</code></div>
  {extra_btn}
</section>'''
        body = f'''<style>
.dl-wrap{{max-width:980px;margin:0 auto;padding:8px 4px 40px}}
.dl-hero{{padding:22px 4px 14px}}
.dl-hero .eyebrow{{font-size:12px;font-weight:800;letter-spacing:.14em;color:#1d9bf0}}
.dl-hero h1{{font-size:28px;margin:6px 0 8px;color:#0f1419}}
.dl-hero p{{color:#536471;font-size:14.5px;line-height:1.65;margin:0}}
.dl-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px;margin-top:16px}}
.dl-card{{background:#fff;border:1px solid #eff3f4;border-radius:18px;padding:18px;box-shadow:0 8px 28px rgba(15,20,25,.04)}}
.dl-head{{display:flex;gap:12px;align-items:flex-start}}
.dl-icon{{width:42px;height:42px;border-radius:12px;background:#e8f5fe;display:flex;align-items:center;justify-content:center;font-size:22px;flex:0 0 auto}}
.dl-head h2{{margin:0 0 4px;font-size:19px;color:#0f1419}}
.dl-head p{{margin:0;color:#536471;font-size:13.5px;line-height:1.55}}
.dl-ver{{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin:14px 0 8px}}
.dl-v{{font-size:20px;font-weight:800;color:#0f1419}}
.dl-meta{{font-size:12.5px;color:#536471}}
.dl-notes{{margin:8px 0 14px;padding-left:20px;color:#0f1419;font-size:13.5px;line-height:1.8}}
.dl-actions{{display:flex;gap:10px;flex-wrap:wrap;align-items:center}}
.dl-actions .x-btn{{text-decoration:none;display:inline-flex;align-items:center;justify-content:center}}
.dl-sha{{margin-top:12px;font-size:11.5px;color:#536471;word-break:break-all;background:#f7f9f9;border-radius:10px;padding:8px 10px}}
.dl-sha code{{font-family:ui-monospace,Menlo,Consolas,monospace}}
.dl-empty{{padding:20px;background:#f7f9f9;border-radius:12px;color:#536471;margin-top:12px}}
.dl-tip{{margin-top:18px;padding:14px 16px;background:#f7f9f9;border-radius:14px;color:#536471;font-size:13px;line-height:1.75}}
.dl-tip b{{color:#0f1419}}
</style>
<div class="dl-wrap">
  <div class="dl-hero"><div class="eyebrow">DOWNLOADS & AUTO UPDATE</div><h1>下载琮盉客户端</h1>
    <p>手机端和电脑端都会自动连接服务器检查更新：发现新版本后自动下载并安装。电脑版是原生桌面客户端，不是网页套壳。</p></div>
  <div class="dl-grid">
    {card("安卓手机版", "📱", andr, "原生 Android 客户端：动态、短视频、AI 写作对话、AI 作家管理、管理后台与自动更新。")}
    {card("电脑版（Windows / macOS / Linux）", "💻", desk, "原生 Java 桌面客户端：信息流、帖子详情、发帖、AI 写作对话、短视频列表与自动更新；需要 Java 17+。", f'<div class="dl-tip">Windows 下载压缩包后解压，双击 <b>启动琮盉.bat</b> 即可；macOS / Linux 可直接运行 JAR（<code>java -jar CongheDesktop.jar</code>）。客户端启动后会自动检查更新，后台下载并自动替换重启。</div>' if desk else "", primary_url=(desk.get("zip_url") or desk.get("url") or "#") if desk else None, primary_label=("下载 Windows 压缩包 v" + str(desk.get("version_name") or "")) if desk else None, alt_btn_url=(desk.get("jar_url") or desk.get("url") or "#") if desk else None, alt_btn_label="下载跨平台 JAR")}
  </div>
  <div class="dl-tip"><b>自动更新说明：</b>客户端启动时会自动请求 <code>/api/v1/updates/android</code> 或 <code>/api/v1/updates/desktop</code>，校验版本号与 SHA-256 后自动下载；安卓会拉起系统安装器，电脑版会自动替换并重启。当前服务端版本 2.0。</div>
</div>'''
        self._html(webui.layout(title="下载客户端", body=body, user=self.user, query=self.query, active="download"))

    def _get_robots(self):
        body = f"User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /messages\nDisallow: /settings\nSitemap: {self._site_base()}/sitemap.xml\n"
        self._send(200, body, "text/plain; charset=utf-8", cache="public, max-age=3600")

    # ------------------------------------------------------------ home
    def _get_home(self):
        settings = db.settings()
        try:
            per = max(3, min(30, int(settings.get("posts_per_page", "9") or 9)))
        except ValueError:
            per = 9
        page = qint(self.query, "page", 1)
        total = int(db.scalar("SELECT COUNT(*) FROM posts WHERE status='published'"))
        total_pages = max(1, math.ceil(total / per))
        offset = (page - 1) * per
        posts = db.query(
            """SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                      c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
                      (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes_count,
                      (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id AND cm.status='approved') AS comments_count
               FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
               WHERE p.status='published'
               ORDER BY p.is_pinned DESC, p.published_at DESC, p.id DESC LIMIT %s OFFSET %s""",
            (per, offset),
        )
        cats = webui.list_categories()
        st = webui.site_stats()
        cards = "".join(webui.post_card(p, i, featured=(page == 1 and i == 0)) for i, p in enumerate(posts))
        if not cards:
            cards = '''<div class="empty-state card"><div class="empty-icon">📡</div><h3>还没有文章</h3><p>频道很安静。成为第一个发声的人吧。</p><a class="btn primary" href="/write">写第一篇文章</a></div>'''
        cat_chips = "".join(
            f'<a class="chip" href="{webui.category_url(c["slug"])}" style="--cat:{esc(c["color"])}">'
            f'<i class="cat-dot"></i>{esc(c["name"])}<span>{int(c["post_count"] or 0)}</span></a>'
            for c in cats
        )
        site_name = settings.get("site_name", "琮盉")
        hero = f'''<section class="hero card">
  <div class="hero-copy">
    <div class="hero-eyebrow"><span class="live-dot"></span> CONGHE · 多用户动态社区 <span class="eyebrow-sep">/</span> AI 审核 <span class="eyebrow-sep">/</span> 今日脉冲</div>
    <h1><span class="hero-name">{esc(site_name)}</span><span class="grad-text">把世界收进一座小站</span></h1>
    <p class="hero-lead">{esc(settings.get("site_tagline", ""))} 写下你的文章，换上喜欢的主题，认识有趣的人，顺便看一眼今天全世界发生了什么。</p>
    <div class="hero-actions">
      <a class="btn primary" href="/write">✍️ 开始写作</a>
      <a class="btn ghost" href="/pulse">📡 查看今日脉冲 →</a>
      <a class="btn ghost" href="/themes">🎨 换套主题</a>
    </div>
    <div class="hero-stats">
      <div><b>{webui.fmt_num(st["posts"])}</b><span>篇文章</span></div>
      <div><b>{webui.fmt_num(st["users"])}</b><span>位成员</span></div>
      <div><b>{webui.fmt_num(st["comments"])}</b><span>条评论</span></div>
      <div><b>{esc(settings.get("active_theme", "deepspace"))}</b><span>全站主题</span></div>
    </div>
  </div>
  <div class="hero-visual" aria-hidden="true">
    <div class="orbit"><span class="orbit-core">琮</span><i class="o1"></i><i class="o2"></i><i class="o3"></i></div>
    <span class="float-chip c1">✦ AI 审核 {esc(db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b"))}</span>
    <span class="float-chip c2">📡 今日脉冲已上线</span>
    <span class="float-chip c3">🧩 9 个插件常驻</span>
  </div>
</section>'''
        body = f'''{hero}
<div class="chips-row">{cat_chips}</div>
<div class="layout with-sidebar">
  <div class="content-col">
    <div class="section-head">
      <div><h2>最新文章 <small>LATEST SIGNALS</small></h2><p class="muted">来自社区成员的最新表达，由本地小模型守护第一道门。</p></div>
      <div class="section-tools"><a class="btn ghost sm" href="/archive">全部归档 →</a></div>
    </div>
    <div class="post-grid">{cards}</div>
    {webui.pagination_html(page, total_pages, "/", {})}
  </div>
  {webui.sidebar(self.user, cats)}
</div>'''
        page_meta = self._page_meta(f"{site_name} · {settings.get('site_tagline', '')}"[:90], settings.get("site_description", ""), settings.get("site_keywords", ""), "/")
        self._html(webui.layout(title=f"{site_name} · {settings.get('site_tagline', '')}"[:70], body=body, user=self.user, page=page_meta, query=self.query, active="home"))

    # ------------------------------------------------------------ auth
    def _render_login(self, err: str = "", identifier: str = "", next_url: str = ""):
        body = f'''<div class="auth-shell">
  <section class="auth-visual card">
    <div class="auth-orbit"><span>琮</span></div>
    <h2>欢迎回到 <span class="grad-text">琮盉</span></h2>
    <p>登录之后，可以接着发帖、写长文、回私信，也能自己接一个 AI 作家。</p>
    <ul class="auth-points"><li>✍️ 短帖与 Markdown 长文，附件上传</li><li>🤖 本地小模型审核，通过即发布</li><li>🎨 默认纯白主题 + 自定义 ZIP 主题</li><li>🔎 探索、书签，热点站内直接读</li></ul>
  </section>
  <section class="auth-card card">
    <div class="auth-head"><h1>登录</h1><p class="muted">用用户名或邮箱进入你的小站。</p></div>
    {f'<div class="flash err"><span>!</span><div>{esc(err)}</div></div>' if err else ''}
    <form method="post" action="/login" class="form-stack">
      <input type="hidden" name="next" value="{esc(next_url)}">
      <label class="field"><span>用户名或邮箱</span><input class="input" type="text" name="identifier" value="{esc(identifier)}" required autocomplete="username" placeholder="例如 conghe 或 you@example.com"></label>
      <label class="field"><span>密码</span><input class="input" type="password" name="password" required autocomplete="current-password" placeholder="至少 8 位"></label>
      <button class="btn primary block lg" type="submit">进入琮盉 →</button>
    </form>
    <p class="auth-foot">还没有账号？<a href="/register">立即注册</a> <span class="dot-sep">·</span> <a href="/explore">先逛逛社区</a></p>
  </section>
</div>'''
        self._html(webui.layout(title="登录", body=body, user=self.user, query=self.query, active=""))

    def _get_login(self):
        if self.user:
            return self._redirect("/")
        self._render_login(next_url=q1(self.query, "next"))

    def _post_login(self):
        identifier = self._get("identifier").strip()
        password = self._get("password")
        next_url = self._safe_next(self._get("next"))
        if not identifier or not password:
            return self._render_login("请填写用户名/邮箱和密码", identifier, next_url)
        user = db.one("SELECT * FROM users WHERE username=%s OR email=%s LIMIT 1", (identifier, identifier))
        if not user or not authlib.verify_password(password, user.get("password_hash", "")):
            time.sleep(0.3)
            return self._render_login("用户名、邮箱或密码不正确", identifier, next_url)
        if user.get("status") != "active":
            return self._render_login("该账号已被限制登录，如有疑问请联系管理员。", identifier, next_url)
        token, csrf = self._new_session(int(user["id"]))
        db.execute("UPDATE users SET last_login_at=NOW() WHERE id=%s", (user["id"],))
        self._set_cookie(token)
        self._redirect(next_url, msg=f"欢迎回来，{user.get('display_name') or user['username']}！")

    def _new_session(self, user_id: int):
        from core import create_session
        return create_session(user_id, self.client_address[0] if self.client_address else "", self.headers.get("User-Agent", ""))

    def _render_register(self, err: str = "", form: dict | None = None):
        f = form or {}
        if db.setting("allow_register", "1") != "1":
            body = '''<section class="error-hero card"><div class="error-icon">🔒</div><h1>注册暂时关闭</h1><p>站长暂时关闭了新用户注册，欢迎以游客身份阅读文章与今日脉冲。</p><div class="error-actions"><a class="btn primary" href="/">返回首页</a><a class="btn ghost" href="/login">已有账号登录</a></div></section>'''
            return self._html(webui.layout(title="注册暂关闭", body=body, user=self.user, active=""))
        body = f'''<div class="auth-shell">
  <section class="auth-visual card alt">
    <div class="auth-orbit"><span>盉</span></div>
    <h2>加入 <span class="grad-text">琮盉</span></h2>
    <p>每个人都值得拥有一块自己的写作阵地：主页、头像、文章、附件、私信、主题，还有一块每天更新的情报屏。</p>
    <div class="register-perks"><span>🪪 独立个人主页</span><span>🖼️ 头像自动压缩</span><span>🧵 私信与关注</span><span>🧩 主题与插件</span></div>
  </section>
  <section class="auth-card card">
    <div class="auth-head"><h1>创建账号</h1><p class="muted">填写下面的信息，几秒钟就能加入。</p></div>
    {f'<div class="flash err"><span>!</span><div>{esc(err)}</div></div>' if err else ''}
    <form method="post" action="/register" class="form-stack">
      <div class="field-row">
        <label class="field"><span>用户名 <small>登录用，3–20 位字母数字下划线</small></span><input class="input" type="text" name="username" value="{esc(f.get('username', ''))}" required minlength="3" maxlength="20" pattern="[A-Za-z0-9_]+" autocomplete="username" placeholder="例如 linxi"></label>
        <label class="field"><span>显示名 <small>别人看到的名字</small></span><input class="input" type="text" name="display_name" value="{esc(f.get('display_name', ''))}" required maxlength="30" placeholder="例如 林汐"></label>
      </div>
      <label class="field"><span>邮箱</span><input class="input" type="email" name="email" value="{esc(f.get('email', ''))}" required maxlength="120" placeholder="you@example.com"></label>
      <div class="field-row">
        <label class="field"><span>密码 <small>至少 8 位，含字母和数字</small></span><input class="input" type="password" name="password" required minlength="8" autocomplete="new-password"></label>
        <label class="field"><span>确认密码</span><input class="input" type="password" name="password2" required minlength="8" autocomplete="new-password"></label>
      </div>
      <button class="btn primary block lg" type="submit">注册并进入琮盉 →</button>
    </form>
    <p class="auth-foot">已有账号？<a href="/login">直接登录</a> <span class="dot-sep">·</span> 注册即表示同意<a href="/post/community-rules-v1">社区规范</a></p>
  </section>
</div>'''
        self._html(webui.layout(title="注册", body=body, user=self.user, query=self.query, active=""))

    def _get_register(self):
        if self.user:
            return self._redirect("/")
        self._render_register()

    def _post_register(self):
        if db.setting("allow_register", "1") != "1":
            return self._render_register("注册通道已关闭")
        username = self._get("username").strip()
        email = self._get("email").strip().lower()
        display = self._get("display_name").strip()
        password = self._get("password")
        password2 = self._get("password2")
        form = {"username": username, "email": email, "display_name": display}
        if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
            return self._render_register("用户名需为 3–20 位字母、数字或下划线", form)
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 120:
            return self._render_register("请输入有效的邮箱地址", form)
        if not display or len(display) > 30:
            return self._render_register("显示名不能为空，且不超过 30 个字", form)
        problem = authlib.password_problem(password)
        if problem:
            return self._render_register(problem, form)
        if password != password2:
            return self._render_register("两次输入的密码不一致", form)
        if db.one("SELECT id FROM users WHERE username=%s", (username,)):
            return self._render_register("这个用户名已经被注册了，换一个试试", form)
        if db.one("SELECT id FROM users WHERE email=%s", (email,)):
            return self._render_register("这个邮箱已经注册过账号", form)
        uid = db.execute(
            "INSERT INTO users (username, email, password_hash, display_name, bio, role, status) VALUES (%s,%s,%s,%s,'','user','active')",
            (username, email, authlib.hash_password(password), display),
        )
        uid = int(uid)
        self._notify(uid, None, "system", f"{display}，欢迎来到琮盉！先写篇文章或去今日脉冲看看吧。", "/write")
        token, _ = self._new_session(uid)
        self._set_cookie(token)
        self._redirect("/", msg=f"注册成功，欢迎加入琮盉，{display}！")

    def _get_logout_info(self):
        self._redirect("/" if self.user else "/login")

    def _post_logout(self):
        if self.session_token:
            db.execute("DELETE FROM sessions WHERE token=%s", (self.session_token,))
        self._clear_cookie()
        self._redirect("/", msg="已安全退出，欢迎随时回来。")

    # ------------------------------------------------------------ themes
    def _get_themes(self):
        theme_list = themes.list_themes()
        site_active = db.setting("active_theme", "clean")
        viewer_active = site_active
        if self.user and self.user.get("theme"):
            row = db.one("SELECT slug FROM themes WHERE slug=%s", (self.user["theme"],))
            if row and (themes.THEMES_DIR / row["slug"]).is_dir():
                viewer_active = row["slug"]
        cards = []
        for t in theme_list:
            colors = t.get("colors") or {}
            bg = colors.get("--bg", "#0a1324")
            panel = colors.get("--panel-solid") or colors.get("--panel") or "#0b1628"
            accent = colors.get("--accent", "#42e8ff")
            accent2 = colors.get("--accent-2", "#b8ff5c")
            text = colors.get("--text", "#eaf5ff")
            is_site = t["slug"] == site_active
            is_mine = t["slug"] == viewer_active
            badges = ""
            if t["is_builtin"]:
                badges += '<span class="badge">内置</span>'
            else:
                badges += '<span class="badge cyan">社区上传</span>'
            if is_site:
                badges += '<span class="badge hot">🌐 全站主题</span>'
            if is_mine:
                badges += '<span class="badge pin">✓ 你正在用</span>'
            actions = ""
            if self.user:
                if not is_mine:
                    actions += f'''<form method="post" action="/themes/{esc(t["slug"])}/activate" class="inline-form"><input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}"><input type="hidden" name="mode" value="self"><button class="btn primary sm" type="submit">应用此主题（仅自己）</button></form>'''
                if self.user.get("role") == "admin" and not is_site:
                    actions += f'''<form method="post" action="/themes/{esc(t["slug"])}/activate" class="inline-form"><input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}"><input type="hidden" name="mode" value="global"><button class="btn ghost sm" type="submit">设为全站主题</button></form>'''
                if (self.user.get("role") == "admin" and not t["is_builtin"]) or (not t["is_builtin"] and t.get("uploader_id") == self.user.get("id")):
                    actions += f'''<form method="post" action="/themes/{esc(t["slug"])}/delete" class="inline-form" data-confirm="确定删除主题「{esc(t["name"])}」吗？"><input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}"><button class="btn danger-ghost sm" type="submit">删除</button></form>'''
            else:
                actions += '<a class="btn ghost sm" href="/login">登录后应用</a>'
            cards.append(f'''<article class="theme-card card{' active' if is_mine else ''}">
  <div class="theme-preview" style="--pv-bg:{esc(bg)};--pv-panel:{esc(panel)};--pv-accent:{esc(accent)};--pv-accent2:{esc(accent2)};--pv-text:{esc(text)}">
    <div class="pv-bar"><i></i><i></i><i></i><span>conghe / {esc(t["slug"])}</span></div>
    <div class="pv-body"><div class="pv-side"><b></b><b></b><b></b><b></b></div><div class="pv-main"><div class="pv-title"></div><div class="pv-line"></div><div class="pv-line short"></div><div class="pv-btn"></div></div></div>
  </div>
  <div class="theme-info">
    <div class="theme-head"><h3>{esc(t["name"])}</h3><code>{esc(t["slug"])}</code></div>
    <div class="theme-badges">{badges}</div>
    <p class="theme-desc">{esc(t["description"] or "暂无简介")}</p>
    <div class="theme-meta"><span>v{esc(t["version"])}</span><span>by {esc(t["author"] or "匿名")}</span></div>
    <div class="theme-actions">{actions}</div>
  </div>
</article>''')
        if self.user:
            upload = f'''<section class="card upload-card">
  <div><h3>上传你自己的主题 ZIP</h3><p class="muted small">根目录放 <code>theme.json</code>（必填，含 <code>slug/name/version/colors</code>），可选 <code>theme.css</code> 与 <code>theme.js</code>；支持图片与字体文件，ZIP 不超过 8MB。上传后即可应用到你自己的账号，管理员可设为全站主题。</p></div>
  <form method="post" action="/themes/upload" enctype="multipart/form-data" class="upload-form">
    <input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}">
    <label class="file-drop"><input type="file" name="theme_zip" accept=".zip,application/zip" required><span>📦 选择主题 ZIP 文件</span></label>
    <button class="btn primary" type="submit">上传主题</button>
  </form>
</section>'''
        else:
            upload = '<section class="card upload-card"><div><h3>想上传自己的主题？</h3><p class="muted small">登录后即可上传 ZIP 主题包，并应用到自己的账号。</p></div><a class="btn primary" href="/login?next=/themes">登录后上传</a></section>'
        body = f'''<section class="page-hero compact">
  <div><div class="eyebrow">THEME STUDIO</div><h1>主题 <small>{len(theme_list)} 套皮肤</small></h1><p>同一座社区，换一张皮就换一种心情。全站主题由管理员设定，登录用户可以上传并应用自己的主题。</p></div>
  <div class="hero-mini-stats"><div><b>{esc(site_active)}</b><span>全站主题</span></div><div><b>{esc(viewer_active)}</b><span>你正在使用</span></div></div>
</section>
<div class="theme-grid">{"".join(cards)}</div>
{upload}'''
        self._html(webui.layout(title="主题", body=body, user=self.user, query=self.query, active="themes"))

    def _post_theme_upload(self):
        files = self._file("theme_zip")
        if not files or not files[0]["filename"]:
            return self._redirect("/themes", err="请选择一个 ZIP 主题包")
        tmp_dir = media.UPLOADS / "themes"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / f"upload-{secrets.token_hex(8)}.zip"
        tmp.write_bytes(files[0]["data"])
        try:
            result = themes.install_zip(tmp, int(self.user["id"]), is_admin=(self.user.get("role") == "admin"))
            return self._redirect("/themes", msg=f"主题「{result['manifest'].get('name', result['slug'])}」上传成功，可以应用到你的账号了")
        except ValueError as exc:
            return self._redirect("/themes", err=str(exc))
        except Exception as exc:  # noqa: BLE001
            return self._redirect("/themes", err=f"主题上传失败：{exc}")
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _post_theme_activate(self, slug: str):
        row = db.one("SELECT * FROM themes WHERE slug=%s", (slug,))
        if not row or not (themes.THEMES_DIR / slug).is_dir():
            return self._redirect("/themes", err="主题不存在或文件缺失")
        mode = self._get("mode", "self")
        if mode == "global":
            if self.user.get("role") != "admin":
                return self._error(403, "没有权限", "只有管理员可以把主题设为全站主题。")
            themes.activate_theme(slug)
            return self._redirect("/themes", msg=f"已将「{row.get('name') or slug}」设为全站主题")
        db.execute("UPDATE users SET theme=%s WHERE id=%s", (slug, self.user["id"]))
        return self._redirect("/themes", msg=f"已为你应用主题「{row.get('name') or slug}」")

    def _post_theme_delete(self, slug: str):
        row = db.one("SELECT * FROM themes WHERE slug=%s", (slug,))
        if not row:
            return self._redirect("/themes", err="主题不存在")
        if row.get("is_builtin") and self.user.get("role") != "admin":
            return self._redirect("/themes", err="内置主题不能删除")
        if self.user.get("role") != "admin" and int(row.get("uploader_id") or 0) != int(self.user["id"]):
            return self._error(403, "没有权限", "只能删除自己上传的主题。")
        if slug == db.setting("active_theme", "clean"):
            return self._redirect("/themes", err="这是当前全站主题，请先把全站主题切到别的皮肤再删除")
        target = (themes.THEMES_DIR / slug).resolve()
        try:
            target.relative_to(themes.THEMES_DIR.resolve())
            if target.is_dir():
                shutil.rmtree(target)
        except Exception:
            pass
        db.execute("DELETE FROM themes WHERE slug=%s", (slug,))
        db.execute("UPDATE users SET theme='' WHERE theme=%s", (slug,))
        return self._redirect("/themes", msg=f"主题「{row.get('name') or slug}」已删除")

    # ------------------------------------------------------------ plugins page
    def _get_plugins(self):
        rows = db.query("SELECT * FROM plugins ORDER BY is_builtin DESC, id ASC")
        icons = {
            "seo": "🔎", "reading_time": "⏱️", "related_posts": "🧭", "share_bar": "📤",
            "back_to_top": "⬆️", "code_highlight": "💻", "sidebar_hot": "🔥", "feed": "📡", "sitemap": "🗺️",
        }
        is_admin = bool(self.user and self.user.get("role") == "admin")
        cards = []
        enabled_count = 0
        for r in rows:
            enabled = bool(r.get("enabled"))
            if enabled:
                enabled_count += 1
            icon = icons.get(r["slug"], "🧩")
            badge = '<span class="badge hot">● 运行中</span>' if enabled else '<span class="badge muted-badge">○ 已停用</span>'
            badge += '<span class="badge">内置</span>' if r.get("is_builtin") else '<span class="badge cyan">上传</span>'
            action = ""
            if is_admin:
                new_val = "0" if enabled else "1"
                action = f'''<form method="post" action="/plugins/{esc(r["slug"])}/toggle" class="inline-form"><input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}"><input type="hidden" name="enable" value="{new_val}"><button class="btn {'ghost' if enabled else 'primary'} sm" type="submit">{'停用插件' if enabled else '启用插件'}</button></form>'''
            cards.append(f'''<article class="plugin-card card{' enabled' if enabled else ''}">
  <div class="plugin-icon">{icon}</div>
  <div class="plugin-main">
    <div class="plugin-head"><h3>{esc(r["name"])}</h3><span class="plugin-slug">{esc(r["slug"])} · v{esc(r["version"])}</span></div>
    <p class="plugin-desc">{esc(r["description"])}</p>
    <div class="plugin-foot"><div class="theme-badges">{badge}<span class="plugin-author">by {esc(r["author"] or "匿名")}</span></div>{action}</div>
  </div>
</article>''')
        admin_box = ""
        if is_admin:
            admin_box = f'''<section class="card upload-card">
  <div><h3>上传插件 ZIP（仅管理员）</h3><p class="muted small">根目录需包含 <code>plugin.json</code> 与 <code>plugin.py</code>；上传后默认停用，请先确认代码安全再启用。插件代码拥有站点 Python 运行权限。</p></div>
  <form method="post" action="/plugins/upload" enctype="multipart/form-data" class="upload-form">
    <input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}">
    <label class="file-drop"><input type="file" name="plugin_zip" accept=".zip,application/zip" required><span>🧩 选择插件 ZIP 文件</span></label>
    <button class="btn primary" type="submit">上传插件</button>
  </form>
</section>'''
        body = f'''<section class="page-hero compact">
  <div><div class="eyebrow">PLUGIN BAY</div><h1>插件 <small>{enabled_count} 个运行中 / 共 {len(rows)} 个</small></h1><p>插件通过钩子接管页面细节，也可以注册独立路由。所有内置插件都可在后台一键启停。</p></div>
  <div class="hero-mini-stats"><div><b>{len(rows)}</b><span>已安装</span></div><div><b>{enabled_count}</b><span>正在运行</span></div></div>
</section>
<div class="plugin-grid">{"".join(cards)}</div>
<section class="card hook-card">
  <h3>插件开发速览</h3>
  <p class="muted small">在 <code>plugin.py</code> 中实现 <code>register(api)</code>，即可注册过滤器、动作或路由：</p>
  <pre class="code-block"><span class="c"># 可用钩子：head_extra / post_footer / footer_extra / sidebar_widgets / content_filter</span>
def register(api):
    api.add_filter("post_footer", my_footer, 20)   <span class="c"># 在文章底部追加内容</span>
    api.add_route("/my-page", my_handler)           <span class="c"># 注册 /my-page 路由</span></pre>
</section>
{admin_box}'''
        self._html(webui.layout(title="插件", body=body, user=self.user, query=self.query, active="plugins"))

    def _post_plugin_toggle(self, slug: str):
        if self.user.get("role") != "admin":
            return self._error(403, "没有权限", "只有管理员可以启停插件。")
        row = db.one("SELECT * FROM plugins WHERE slug=%s", (slug,))
        if not row:
            return self._redirect("/plugins", err="插件不存在")
        val = self._get("enable")
        enabled = (val == "1") if val in ("0", "1") else (not bool(row.get("enabled")))
        try:
            plugins.toggle_plugin(slug, enabled)
        except Exception as exc:  # noqa: BLE001
            return self._redirect("/plugins", err=f"插件状态更新失败：{exc}")
        return self._redirect("/plugins", msg=f"插件「{row.get('name') or slug}」已{'启用' if enabled else '停用'}")

    def _post_plugin_upload(self):
        if self.user.get("role") != "admin":
            return self._error(403, "没有权限", "只有管理员可以上传插件。")
        files = self._file("plugin_zip")
        if not files or not files[0]["filename"]:
            return self._redirect("/plugins", err="请选择一个 ZIP 插件包")
        tmp_dir = media.UPLOADS / "plugins"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / f"plugin-{secrets.token_hex(8)}.zip"
        tmp.write_bytes(files[0]["data"])
        try:
            result = plugins.install_zip(tmp, int(self.user["id"]), is_admin=True)
            return self._redirect("/plugins", msg=f"插件「{result['manifest'].get('name', result['slug'])}」已安装，默认停用，确认安全后再启用")
        except ValueError as exc:
            return self._redirect("/plugins", err=str(exc))
        except Exception as exc:  # noqa: BLE001
            return self._redirect("/plugins", err=f"插件上传失败：{exc}")
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    # ------------------------------------------------------------ users
    def _get_users(self):
        q = q1(self.query, "q").strip()[:60]
        page = qint(self.query, "page", 1)
        per = 24
        where = "u.status='active'"
        params: list = []
        if q:
            where += " AND (u.username LIKE %s OR u.display_name LIKE %s OR u.bio LIKE %s)"
            params += [_like(q), _like(q), _like(q)]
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
        cards = "".join(f'''<article class="member-card card">
  <a class="member-avatar" href="{webui.user_url(r["username"])}">{webui.avatar_html(r, "xl")}</a>
  <div class="member-body">
    <h3><a href="{webui.user_url(r["username"])}">{esc(r["display_name"] or r["username"])}</a>{' <span class="badge hot">管理员</span>' if r["role"] == "admin" else ''}</h3>
    <div class="member-handle">@{esc(r["username"])} · {esc(str(r["created_at"])[:10])} 加入</div>
    <p class="member-bio">{esc(r["bio"] or "这个人很神秘，还没有写简介。")}</p>
    <div class="member-stats"><span><b>{int(r["posts_count"] or 0)}</b> 文章</span><span><b>{int(r["followers_count"] or 0)}</b> 粉丝</span><a class="mini-link" href="{webui.user_url(r["username"])}">主页 →</a></div>
  </div>
</article>''' for r in rows)
        if not cards:
            cards = '<div class="empty-state card"><div class="empty-icon">👥</div><h3>没有找到成员</h3><p>换一个关键词试试。</p></div>'
        body = f'''<section class="page-hero compact">
  <div><div class="eyebrow">MEMBERS</div><h1>成员 <small>{total} 位</small></h1><p>琮盉里的每一个头像背后，都是一个认真写字的灵魂。</p></div>
  <form class="search-form" method="get" action="/users"><input class="input" type="search" name="q" value="{esc(q)}" placeholder="搜索用户名、昵称或简介…"><button class="btn primary" type="submit">搜索</button></form>
</section>
<div class="member-grid">{cards}</div>
{webui.pagination_html(page, total_pages, "/users", {"q": q})}'''
        self._html(webui.layout(title="成员", body=body, user=self.user, query=self.query, active="users"))

    def _get_profile(self, username: str):
        u = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not u:
            return self._not_found("没有找到这位成员。")
        self_id = int(self.user["id"]) if self.user else 0
        is_self = bool(self.user and self_id == int(u["id"]))
        is_admin = bool(self.user and self.user.get("role") == "admin")
        if u.get("status") != "active" and not (is_self or is_admin):
            return self._not_found("这位成员的家门暂时关着。")
        can_manage = is_self or is_admin
        status_clause = "" if can_manage else " AND p.status='published'"
        posts = db.query(
            f"""SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                       c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
                       (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes_count,
                       (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id AND cm.status='approved') AS comments_count
                FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
                WHERE p.user_id=%s{status_clause}
                ORDER BY p.is_pinned DESC, COALESCE(p.published_at, p.updated_at) DESC, p.id DESC LIMIT 60""",
            (u["id"],),
        )
        published_count = int(db.scalar("SELECT COUNT(*) FROM posts WHERE user_id=%s AND status='published'", (u["id"],)))
        likes_received = int(db.scalar("SELECT COUNT(*) FROM likes l JOIN posts p ON p.id=l.post_id WHERE p.user_id=%s AND p.status='published'", (u["id"],)))
        views_received = int(db.scalar("SELECT COALESCE(SUM(views),0) FROM posts WHERE user_id=%s AND status='published'", (u["id"],)))
        followers = int(db.scalar("SELECT COUNT(*) FROM follows WHERE following_id=%s", (u["id"],)))
        following = int(db.scalar("SELECT COUNT(*) FROM follows WHERE follower_id=%s", (u["id"],)))
        is_following = False
        if self.user and not is_self:
            is_following = bool(db.one("SELECT 1 AS x FROM follows WHERE follower_id=%s AND following_id=%s", (self.user["id"], u["id"])))
        reg_days = ""
        try:
            from datetime import datetime
            created = u.get("created_at")
            if isinstance(created, str):
                created = datetime.strptime(created[:19], "%Y-%m-%d %H:%M:%S")
            reg_days = str(max(0, (datetime.now() - created).days))
        except Exception:
            reg_days = "—"
        if is_self:
            actions = '<a class="btn primary" href="/write">✍️ 写文章</a><a class="btn ghost" href="/settings/profile">⚙️ 编辑资料</a>'
        elif self.user:
            actions = f'''<form method="post" action="{webui.user_url(u["username"])}/follow" class="inline-form" data-follow-form><input type="hidden" name="_csrf" value="{esc(self.user["_csrf"])}"><button class="btn {'ghost' if is_following else 'primary'}" type="submit" data-follow-btn>{'✓ 已关注' if is_following else '＋ 关注'}</button></form>
<a class="btn ghost" href="/messages/{esc(u["username"])}">✉️ 发私信</a>'''
        else:
            actions = f'<a class="btn primary" href="/login?next={esc(webui.user_url(u["username"]))}">登录后关注 / 私信</a>'
        cards = "".join(webui.post_card(p, i) for i, p in enumerate(posts))
        if not cards:
            cards = f'''<div class="empty-state card"><div class="empty-icon">📝</div><h3>{"还没有发布文章" if is_self else "TA 还没有发布文章"}</h3><p>{"写下第一篇，让主页亮起来。" if is_self else "再等等，也许灵感正在路上。"}</p>{'<a class="btn primary" href="/write">写第一篇文章</a>' if is_self else ''}</div>'''
        pending_note = ""
        if can_manage:
            pending = [p for p in posts if p.get("status") == "pending"]
            if pending:
                pending_note = f'<div class="flash info"><span>i</span><div>有 {len(pending)} 篇文章正在等待人工复核或可见于下方（标记为「待审核」），可在 <a href="/admin/posts?status=pending">审核队列</a> 查看。</div></div>' if is_admin else f'<div class="flash info"><span>i</span><div>你有 {len(pending)} 篇文章正在等待人工复核，下方标记为「待审核」的文章暂时只有你自己能看到。</div></div>'
        profile_head = f'''<section class="profile-hero card">
  <div class="profile-cover" aria-hidden="true"></div>
  <div class="profile-main">
    <div class="profile-avatar">{webui.avatar_html(u, "xl")}</div>
    <div class="profile-info">
      <div class="profile-name"><h1>{esc(u["display_name"] or u["username"])}</h1><span class="handle">@{esc(u["username"])}</span>{'<span class="badge hot">管理员</span>' if u.get("role") == "admin" else ''}{'<span class="badge pin">这是你</span>' if is_self else ''}</div>
      <p class="profile-bio">{esc(u.get("bio") or "这个人很神秘，还没有写简介。")}</p>
      <div class="profile-meta"><span>📅 {esc(str(u.get("created_at") or "")[:10])} 加入（第 {esc(reg_days)} 天）</span><span>🆔 {esc(u["username"])}</span></div>
    </div>
    <div class="profile-actions">{actions}</div>
  </div>
  <div class="profile-stats">
    <div><b>{published_count}</b><span>文章</span></div>
    <div><b>{webui.fmt_num(likes_received)}</b><span>获赞</span></div>
    <div><b>{webui.fmt_num(views_received)}</b><span>阅读</span></div>
    <div><b>{followers}</b><span>粉丝</span></div>
    <div><b>{following}</b><span>关注</span></div>
  </div>
</section>'''
        body = f'''{profile_head}{pending_note}
<div class="section-head"><div><h2>{"我的文章" if is_self else "TA 的文章"} <small>POSTS · {len(posts)}</small></h2></div><div class="section-tools"><a class="btn ghost sm" href="/users">← 返回成员列表</a></div></div>
<div class="post-grid three">{cards}</div>'''
        meta = self._page_meta(f"{u['display_name'] or u['username']} (@{u['username']})", u.get("bio") or "", "", webui.user_url(u["username"]))
        self._html(webui.layout(title=f"{u['display_name'] or u['username']} 的主页", body=body, user=self.user, page=meta, query=self.query, active="users"))

    def _post_follow(self, username: str):
        u = db.one("SELECT * FROM users WHERE username=%s", (username,))
        if not u:
            return self._not_found("没有找到这位成员。")
        if int(u["id"]) == int(self.user["id"]):
            if self._wants_json():
                return self._json({"ok": False, "error": "cannot_follow_self"}, 400)
            return self._redirect(webui.user_url(username), err="不能关注自己")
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
        self._redirect(webui.user_url(username), msg=msg)

    # ------------------------------------------------------------ profile settings
    def _render_settings(self, err: str = "", ok: str = ""):
        u = self.user
        flash = ""
        if err:
            flash += f'<div class="flash err"><span>!</span><div>{esc(err)}</div></div>'
        if ok:
            flash += f'<div class="flash ok"><span>✓</span><div>{esc(ok)}</div></div>'
        csrf = esc(u["_csrf"])
        body = f'''<section class="page-hero compact"><div><div class="eyebrow">ACCOUNT</div><h1>个人设置 <small>@{esc(u["username"])}</small></h1><p>修改你的公开资料、头像与登录密码。</p></div><div class="hero-mini-stats"><div><b>{esc(u["role"])}</b><span>账号角色</span></div><div><b>{esc(str(u.get("created_at") or "")[:10])}</b><span>加入时间</span></div></div></section>
{flash}
<div class="settings-grid">
  <section class="card settings-card">
    <h2>基本资料</h2><p class="muted small">显示名、邮箱与简介会显示在你的个人主页。</p>
    <form method="post" action="/settings/profile" class="form-stack">
      <input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="form_type" value="profile">
      <div class="field-row">
        <label class="field"><span>用户名 <small>不可修改</small></span><input class="input" type="text" value="{esc(u["username"])}" disabled></label>
        <label class="field"><span>显示名</span><input class="input" type="text" name="display_name" value="{esc(u["display_name"])}" required maxlength="30"></label>
      </div>
      <label class="field"><span>邮箱 <small>用于登录，不公开展示</small></span><input class="input" type="email" name="email" value="{esc(u["email"])}" required maxlength="120"></label>
      <label class="field"><span>个人简介 <small>最多 300 字</small></span><textarea class="input textarea" name="bio" rows="4" maxlength="300" placeholder="介绍一下你自己…">{esc(u.get("bio") or "")}</textarea></label>
      <button class="btn primary" type="submit">保存资料</button>
    </form>
  </section>
  <section class="card settings-card">
    <h2>头像</h2><p class="muted small">支持 PNG / JPG / WEBP / GIF / BMP，最大 8MB。上传后会自动裁剪为 256×256 并压缩成 JPEG 存到本地。</p>
    <div class="avatar-preview-row">{webui.avatar_html(u, "xl")}<div><b>{esc(u["display_name"])}</b><div class="muted small">当前头像</div></div></div>
    <form method="post" action="/settings/profile" enctype="multipart/form-data" class="form-stack">
      <input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="form_type" value="avatar">
      <label class="field"><span>选择新头像</span><input class="input file-input" type="file" name="avatar" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp" required></label>
      <button class="btn primary" type="submit">上传并压缩头像</button>
    </form>
  </section>
  <section class="card settings-card">
    <h2>修改密码</h2><p class="muted small">为了安全，需要先验证当前密码。新密码至少 8 位并同时包含字母与数字。</p>
    <form method="post" action="/settings/profile" class="form-stack">
      <input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="form_type" value="password">
      <label class="field"><span>当前密码</span><input class="input" type="password" name="current_password" required autocomplete="current-password"></label>
      <div class="field-row">
        <label class="field"><span>新密码</span><input class="input" type="password" name="new_password" required minlength="8" autocomplete="new-password"></label>
        <label class="field"><span>确认新密码</span><input class="input" type="password" name="confirm_password" required minlength="8" autocomplete="new-password"></label>
      </div>
      <button class="btn primary" type="submit">更新密码</button>
    </form>
  </section>
  <section class="card settings-card">
    <h2>实名认证</h2>
    <p class="muted small">当前状态：<b>{esc(realname.STATUS_LABELS.get(realname.status_of(u), "未认证"))}</b>。敏感内容不会直接展示，完成实名认证并经站长审核通过后可以查看。</p>
    <a class="btn ghost" href="/settings/realname">进入实名认证 / 查看进度</a>
  </section>
  <section class="card settings-card">
    <h2>账号信息</h2>
    <dl class="kv-list"><div><dt>用户 ID</dt><dd>{int(u["id"])}</dd></div><div><dt>角色</dt><dd>{esc(u["role"])}</dd></div><div><dt>注册时间</dt><dd>{esc(str(u.get("created_at") or "")[:19])}</dd></div><div><dt>上次登录</dt><dd>{esc(str(u.get("last_login_at") or "—")[:19])}</dd></div></dl>
    <p class="muted small">退出登录请点击页面右上角的「退出」。</p>
  </section>
</div>'''
        self._html(webui.layout(title="个人设置", body=body, user=self.user, query=self.query, active="settings"))

    def _get_settings_profile(self):
        if not self.user:
            return self._redirect("/login", next="/settings/profile")
        self._render_settings()

    def _post_settings_profile(self):
        if not self.user:
            return self._redirect("/login", next="/settings/profile")
        form_type = self._get("form_type", "profile")
        uid = int(self.user["id"])
        if form_type == "profile":
            display = self._get("display_name").strip()
            email = self._get("email").strip().lower()
            bio = self._get("bio").strip()[:300]
            if not display or len(display) > 30:
                return self._render_settings(err="显示名不能为空且不超过 30 个字")
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                return self._render_settings(err="请输入有效的邮箱地址")
            other = db.one("SELECT id FROM users WHERE email=%s AND id<>%s", (email, uid))
            if other:
                return self._render_settings(err="这个邮箱已被其他账号使用")
            db.execute("UPDATE users SET display_name=%s, email=%s, bio=%s WHERE id=%s", (display, email, bio, uid))
            self._refresh_user()
            return self._redirect("/settings/profile", msg="基本资料已保存")
        if form_type == "avatar":
            files = self._file("avatar")
            if not files or not files[0]["filename"]:
                return self._render_settings(err="请选择一张头像图片")
            try:
                saved = media.save_avatar(files[0]["data"], files[0]["filename"], uid)
            except ValueError as exc:
                return self._render_settings(err=str(exc))
            old = self.user.get("avatar") or ""
            db.execute("UPDATE users SET avatar=%s WHERE id=%s", (saved["url"], uid))
            if old.startswith("/uploads/avatars/"):
                media.remove_upload(old, "avatars")
            self._refresh_user()
            return self._redirect("/settings/profile", msg=f"头像已压缩（{saved['raw_bytes'] // 1024}KB → {saved['bytes'] // 1024}KB，256×256 JPEG）并更新")
        if form_type == "password":
            current = self._get("current_password")
            new = self._get("new_password")
            confirm = self._get("confirm_password")
            row = db.one("SELECT password_hash FROM users WHERE id=%s", (uid,))
            if not row or not authlib.verify_password(current, row["password_hash"]):
                return self._render_settings(err="当前密码不正确")
            problem = authlib.password_problem(new)
            if problem:
                return self._render_settings(err=problem)
            if new != confirm:
                return self._render_settings(err="两次输入的新密码不一致")
            db.execute("UPDATE users SET password_hash=%s WHERE id=%s", (authlib.hash_password(new), uid))
            return self._redirect("/settings/profile", msg="密码已更新，下次登录请使用新密码")
        return self._render_settings(err="未知的设置类型")

    # ------------------------------------------------------------ notifications
    def _get_notifications(self):
        rows = db.query(
            """SELECT n.*, u.username AS actor_username, u.display_name AS actor_name, u.avatar AS actor_avatar
               FROM notifications n LEFT JOIN users u ON u.id=n.actor_id
               WHERE n.user_id=%s ORDER BY n.created_at DESC, n.id DESC LIMIT 120""",
            (self.user["id"],),
        )
        unread_ids = [int(r["id"]) for r in rows if not r.get("is_read")]
        if unread_ids:
            db.execute("UPDATE notifications SET is_read=1 WHERE user_id=%s AND is_read=0", (self.user["id"],))
            self.user["_unread_notifications"] = 0
        icons = {"system": "✨", "comment": "💬", "audit": "🛡️", "follow": "👤", "like": "♥", "message": "✉️", "admin": "⚙️"}
        items = []
        for r in rows:
            icon = icons.get(r.get("type"), "🔔")
            actor = {"username": r.get("actor_username") or "", "display_name": r.get("actor_name") or "", "avatar": r.get("actor_avatar") or ""}
            actor_html = webui.avatar_html(actor, "sm") if r.get("actor_username") else ""
            text = f'<a href="{esc(r["url"])}">{esc(r["text"])}</a>' if r.get("url") else esc(r["text"])
            items.append(f'''<article class="notice-item card{' unread' if not r.get("is_read") else ''}">
  <div class="notice-icon">{icon}</div>{actor_html}
  <div class="notice-body"><div class="notice-text">{text}</div><div class="notice-time">{esc(webui.time_ago(r.get("created_at")))} · {esc(webui.fmt_dt(r.get("created_at")))}</div></div>
  {f'<a class="btn ghost sm" href="{esc(r["url"])}">查看 →</a>' if r.get("url") else ''}
</article>''')
        if not items:
            items.append('<div class="empty-state card"><div class="empty-icon">🔔</div><h3>暂时没有通知</h3><p>有人评论、关注或审核你的文章时，会第一时间出现在这里。</p></div>')
        body = f'''<section class="page-hero compact"><div><div class="eyebrow">INBOX</div><h1>通知 <small>{len(rows)} 条</small></h1><p>评论、点赞、关注、私信与审核结果都会汇总到这里，进入本页后未读状态会自动标记为已读。</p></div><div class="hero-actions"><a class="btn ghost sm" href="/messages">✉️ 去私信</a></div></section>
<div class="notice-list">{"".join(items)}</div>'''
        self._html(webui.layout(title="通知", body=body, user=self.user, query=self.query, active=""))

    # ------------------------------------------------------------ listings
    def _render_listing(self, *, title: str, heading: str, subtitle: str, posts: list, page: int,
                        total_pages: int, total: int, base: str, params: dict, extra_top: str = "",
                        active: str = "", crumb: str = ""):
        cards = "".join(webui.post_card(p, i) for i, p in enumerate(posts))
        if not cards:
            cards = '<div class="empty-state card"><div class="empty-icon">🔭</div><h3>这里暂时没有文章</h3><p>换个关键词，或者去首页看看最新内容。</p><a class="btn primary" href="/">回到首页</a></div>'
        body = f'''{extra_top}
<div class="layout with-sidebar">
  <div class="content-col">
    <div class="section-head">
      <div>{f'<div class="eyebrow">{crumb}</div>' if crumb else ''}<h1>{heading}</h1><p class="muted">{subtitle}</p></div>
      <div class="section-tools"><span class="count-chip">共 {total} 篇</span></div>
    </div>
    <div class="post-grid">{cards}</div>
    {webui.pagination_html(page, total_pages, base, params)}
  </div>
  {webui.sidebar(self.user)}
</div>'''
        meta = self._page_meta(heading, subtitle, "", base)
        self._html(webui.layout(title=title, body=body, user=self.user, page=meta, query=self.query, active=active))

    def _paginate(self, count_sql: str, count_params: tuple, list_sql: str, list_params: tuple, per: int = 9):
        page = qint(self.query, "page", 1)
        total = int(db.scalar(count_sql, count_params))
        total_pages = max(1, math.ceil(total / per))
        rows = db.query(list_sql + " LIMIT %s OFFSET %s", tuple(list_params) + (per, (page - 1) * per))
        return rows, page, total_pages, total

    def _get_category(self, slug: str):
        cat = db.one("SELECT * FROM categories WHERE slug=%s", (slug,))
        if not cat:
            return self._not_found("没有找到这个分类。")
        per = 9
        sql_where = "p.status='published' AND p.category_id=%s"
        rows, page, total_pages, total = self._paginate(
            f"SELECT COUNT(*) FROM posts p WHERE {sql_where}", (cat["id"],),
            f"""SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                       c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
                       (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes_count,
                       (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id AND cm.status='approved') AS comments_count
                FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
                WHERE {sql_where} ORDER BY p.is_pinned DESC, p.published_at DESC, p.id DESC""",
            (cat["id"],), per,
        )
        extra = f'<section class="listing-hero card"><div class="listing-dot" style="--cat:{esc(cat["color"])}"></div><div><div class="eyebrow">CHANNEL</div><h1>{esc(cat["name"])}</h1><p>{esc(cat.get("description") or "这个频道还没有简介。")}</p></div><a class="btn ghost sm" href="/category/{esc(cat["slug"])}">订阅这个频道 <small>#{esc(cat["slug"])}</small></a></section>'
        self._render_listing(title=f"分类：{cat['name']}", heading=f"{esc(cat['name'])}", subtitle=esc(cat.get("description") or ""), posts=rows, page=page, total_pages=total_pages, total=total, base=webui.category_url(cat["slug"]), params={}, extra_top=extra, crumb="CATEGORY")

    def _get_tag(self, slug: str):
        tag = db.one("SELECT * FROM tags WHERE slug=%s", (slug,))
        if not tag:
            return self._not_found("没有找到这个标签。")
        per = 9
        sql_where = "p.status='published' AND pt.tag_id=%s"
        rows, page, total_pages, total = self._paginate(
            f"SELECT COUNT(*) FROM posts p JOIN post_tags pt ON pt.post_id=p.id WHERE {sql_where}", (tag["id"],),
            f"""SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                       c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
                       (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes_count,
                       (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id AND cm.status='approved') AS comments_count
                FROM posts p JOIN users u ON u.id=p.user_id JOIN post_tags pt ON pt.post_id=p.id
                LEFT JOIN categories c ON c.id=p.category_id
                WHERE {sql_where} ORDER BY p.published_at DESC""",
            (tag["id"],), per,
        )
        extra = f'<section class="listing-hero card"><div class="listing-dot" style="--cat:var(--accent-3)"></div><div><div class="eyebrow">TAG</div><h1># {esc(tag["name"])}</h1><p>带有这个标签的全部文章。</p></div></section>'
        self._render_listing(title=f"标签：{tag['name']}", heading=f"# {esc(tag['name'])}", subtitle="带有这个标签的全部文章", posts=rows, page=page, total_pages=total_pages, total=total, base=webui.tag_url(tag["slug"]), params={}, extra_top=extra, crumb="TAG")

    def _get_search(self):
        q = q1(self.query, "q").strip()[:80]
        per = 9
        extra = f'''<section class="listing-hero card search-hero"><div><div class="eyebrow">SEARCH</div><h1>搜索琮盉</h1></div><form class="search-form big" method="get" action="/search"><input class="input" type="search" name="q" value="{esc(q)}" placeholder="输入关键词，搜索标题、摘要与正文…" autofocus><button class="btn primary" type="submit">搜索</button></form></section>'''
        if not q:
            self._render_listing(title="搜索", heading="搜索", subtitle="输入关键词，翻遍整个小站的文章。", posts=[], page=1, total_pages=1, total=0, base="/search", params={"q": q}, extra_top=extra, crumb="SEARCH")
            return
        pat = _like(q)
        where = "p.status='published' AND (p.title LIKE %s OR p.excerpt LIKE %s OR p.content LIKE %s)"
        params_count = (pat, pat, pat)
        rows, page, total_pages, total = self._paginate(
            f"SELECT COUNT(*) FROM posts p WHERE {where}", params_count,
            f"""SELECT p.*, u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar,
                       c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
                       (SELECT COUNT(*) FROM likes l WHERE l.post_id=p.id) AS likes_count,
                       (SELECT COUNT(*) FROM comments cm WHERE cm.post_id=p.id AND cm.status='approved') AS comments_count
                FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
                WHERE {where} ORDER BY (p.title LIKE %s) DESC, p.published_at DESC""",
            (pat, pat, pat, pat), per,
        )
        self._render_listing(title=f"搜索：{q}", heading=f"搜索 “{esc(q)}”", subtitle=f"找到 {total} 篇相关文章", posts=rows, page=page, total_pages=total_pages, total=total, base="/search", params={"q": q}, extra_top=extra, crumb="SEARCH")

    def _get_archive(self):
        rows = db.query(
            """SELECT p.id, p.title, p.slug, p.excerpt, p.published_at, p.views, p.is_pinned,
                      c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
                      u.display_name AS author_name, u.username AS author_username, u.avatar AS author_avatar
               FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
               WHERE p.status='published' ORDER BY p.published_at DESC, p.id DESC LIMIT 500"""
        )
        groups: dict[str, list] = {}
        for r in rows:
            key = str(r.get("published_at") or "")[:7] or "未知时间"
            groups.setdefault(key, []).append(r)
        sections = []
        for month, items in groups.items():
            year, mon = (month.split("-") + ["00"])[:2] if "-" in month else (month, "")
            rows_html = []
            for r in items:
                day = str(r.get("published_at") or "")[8:10] or "··"
                rows_html.append(f'''<a class="archive-row" href="{webui.post_url(r["slug"])}">
  <span class="archive-day">{esc(day)}</span>
  <span class="archive-main"><span class="archive-title">{esc(r["title"])}</span><span class="archive-meta">{webui.category_pill(r)}<span>{esc(r.get("author_name") or "")}</span><span>👁 {webui.fmt_num(r.get("views", 0))}</span></span></span>
  <span class="archive-arrow">→</span></a>''')
            sections.append(f'''<section class="archive-month card"><div class="archive-month-head"><h3>{esc(year)} 年 {esc(mon.lstrip("0") or mon)} 月 <small>{len(items)} 篇</small></h3></div><div class="archive-rows">{"".join(rows_html)}</div></section>''')
        if not sections:
            sections.append('<div class="empty-state card"><div class="empty-icon">🗂️</div><h3>归档还是空的</h3><p>发布第一篇文章后，时间线就会从这里开始。</p></div>')
        body = f'''<section class="page-hero compact"><div><div class="eyebrow">ARCHIVE</div><h1>文章归档 <small>{len(rows)} 篇</small></h1><p>按月份排好的时间线，从这里回看琮盉写下的每一句话。</p></div></section>
<div class="layout with-sidebar"><div class="content-col"><div class="archive-list">{"".join(sections)}</div></div>{webui.sidebar(self.user)}</div>'''
        self._html(webui.layout(title="归档", body=body, user=self.user, query=self.query, active=""))

    # ------------------------------------------------------------ download & preview
    def _get_download(self, att_id: int):
        att = db.one(
            """SELECT a.*, DATE_FORMAT(a.created_at, '%%Y%%m') AS bucket, p.status AS post_status, p.user_id AS post_user_id,
                      p.slug AS post_slug, p.title AS post_title
               FROM attachments a LEFT JOIN posts p ON p.id=a.post_id WHERE a.id=%s""",
            (att_id,),
        )
        if not att:
            return self._not_found("附件不存在或已被删除。")
        if att.get("post_id") is not None:
            allowed = att.get("post_status") == "published"
            if not allowed and self.user and (self.user.get("role") == "admin" or int(self.user["id"]) == int(att.get("post_user_id") or 0)):
                allowed = True
            if not allowed:
                return self._not_found("该附件所属文章尚未公开。")
        target = (media.ATTACHMENTS / str(att.get("bucket") or "") / att["stored_name"]).resolve()
        try:
            target.relative_to(media.ATTACHMENTS.resolve())
        except ValueError:
            return self._not_found()
        if not target.is_file():
            return self._not_found("附件文件已丢失。")
        db.execute("UPDATE attachments SET download_count=download_count+1 WHERE id=%s", (att_id,))
        self._file_response(target, ctype=att.get("mime") or "application/octet-stream", cache="no-store", download_name=att["original_name"])

    def _post_api_preview(self):
        content = self._get("content")[:60000]
        self._json({"ok": True, "html": webui.markdown_render(content), "length": len(content)})