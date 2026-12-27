#!/usr/bin/env python3
"""X-style white flat UI overrides (part 2): themes, plugins, auth, pulse."""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import db
import media
import social_ui
import themes
import webui
from webui import esc, q1
from routes_ui import UIRoutes, _x_head, _pill

PULSE_DIR = Path(__file__).resolve().parent / "pulse"
SNAPSHOT_PATH = PULSE_DIR / "data" / "snapshot.json"
STATUS_PATH = PULSE_DIR / "data" / "status.json"


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


class UIMoreRoutes(UIRoutes):
    # ------------------------------------------------------------------ themes
    def _get_themes(self):
        theme_list = themes.list_themes()
        site_active = db.setting("active_theme", "clean")
        viewer_active = site_active
        if self.user and self.user.get("theme"):
            row = db.one("SELECT slug FROM themes WHERE slug=%s", (self.user["theme"],))
            if row and (themes.THEMES_DIR / row["slug"]).is_dir():
                viewer_active = row["slug"]
        csrf = esc(self.user["_csrf"]) if self.user else ""
        rows_html = []
        for t in theme_list:
            colors = t.get("colors") or {}
            bg = colors.get("--bg", "#ffffff")
            panel = colors.get("--panel-solid") or colors.get("--panel") or "#f7f9f9"
            accent = colors.get("--accent", "#1d9bf0")
            accent2 = colors.get("--accent-2", colors.get("--accent-3", "#536471"))
            text = colors.get("--text", "#0f1419")
            is_site = t["slug"] == site_active
            is_mine = t["slug"] == viewer_active
            badges = ""
            if t["is_builtin"]:
                badges += '<span class="x-pill">内置</span>'
            else:
                badges += '<span class="x-pill blue">社区上传</span>'
            if is_site:
                badges += '<span class="x-pill dark">全站</span>'
            if is_mine:
                badges += '<span class="x-pill green">正在用</span>'
            actions = ""
            if self.user:
                if not is_mine:
                    actions += f'''<form method="post" action="/themes/{esc(t["slug"])}/activate"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="mode" value="self"><button class="x-btn primary sm" type="submit">用这个</button></form>'''
                if self.user.get("role") == "admin" and not is_site:
                    actions += f'''<form method="post" action="/themes/{esc(t["slug"])}/activate"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="mode" value="global"><button class="x-btn ghost sm" type="submit">设为全站</button></form>'''
                if (self.user.get("role") == "admin" and not t["is_builtin"]) or (not t["is_builtin"] and t.get("uploader_id") == self.user.get("id")):
                    actions += f'''<form method="post" action="/themes/{esc(t["slug"])}/delete" data-confirm="确定删除主题「{esc(t["name"])}」吗？"><input type="hidden" name="_csrf" value="{csrf}"><button class="x-btn danger sm" type="submit">删除</button></form>'''
            else:
                actions += '<a class="x-btn ghost sm" href="/login?next=/themes">登录后应用</a>'
            sw = f'<span class="x-theme-swatch" style="background:{esc(bg)};border-color:rgba(15,20,25,.12)"><i style="background:{esc(text)}"></i><i style="background:{esc(accent)}"></i><i style="background:{esc(accent2)}"></i><i style="background:{esc(panel)};border:1px solid rgba(15,20,25,.1)"></i></span>'
            rows_html.append(f'''<article class="x-theme-row{' active' if is_mine else ''}">
  {sw}
  <div class="x-theme-main">
    <div class="x-theme-title"><b>{esc(t["name"])}</b><code>{esc(t["slug"])}</code></div>
    <p class="x-theme-desc">{esc(t["description"] or "暂无简介")}</p>
    <div class="x-theme-meta">{badges}<span>v{esc(t["version"])}</span><span>by {esc(t["author"] or "匿名")}</span></div>
  </div>
  <div class="x-theme-actions">{actions}</div>
</article>''')
        if self.user:
            upload = f'''<section class="x-form-sec x-theme-upload">
    <h2>上传自己的主题</h2>
    <p class="x-muted">把 <code>theme.json</code>（必填，含 slug / name / version / colors）放进 ZIP 根目录，可选 <code>theme.css</code>、<code>theme.js</code> 和图片字体；ZIP 不超过 8MB。上传后先应用到自己账号，管理员可以设为全站。</p>
    <form method="post" action="/themes/upload" enctype="multipart/form-data" class="x-upload-row">
      <input type="hidden" name="_csrf" value="{csrf}">
      <label class="x-file-pick"><input type="file" name="theme_zip" accept=".zip,application/zip" required><span>{social_ui.icon("palette", 18)} 选择主题 ZIP</span></label>
      <button class="x-btn primary" type="submit">上传主题</button>
    </form>
  </section>'''
        else:
            upload = '<section class="x-form-sec x-theme-upload"><h2>想上传自己的主题？</h2><p class="x-muted">登录后就能上传 ZIP 主题包，并把它应用到你自己的账号。</p><a class="x-btn primary" href="/login?next=/themes">登录后上传</a></section>'
        tabs = f'<span class="x-tab active">全部 {len(theme_list)}</span><span class="x-tab">全站：{esc(site_active)}</span><span class="x-tab">我在用：{esc(viewer_active)}</span>'
        body = _x_head("主题", "白底、扁平、没有渐变。全站主题由管理员设定，登录用户可以上传 ZIP 并只应用给自己。", back="/", tabs=tabs) + f'<div class="x-theme-list">{"".join(rows_html)}</div>' + upload
        self._x_render("主题", body, active="themes")

    # ------------------------------------------------------------------ plugins
    def _get_plugins(self):
        rows = db.query("SELECT * FROM plugins ORDER BY is_builtin DESC, id ASC")
        icon_map = {
            "seo": "explore", "reading_time": "views", "related_posts": "link", "share_bar": "share",
            "back_to_top": "chevron_right", "code_highlight": "write", "sidebar_hot": "flame",
            "feed": "send", "sitemap": "explore",
        }
        is_admin = bool(self.user and self.user.get("role") == "admin")
        csrf = esc(self.user["_csrf"]) if self.user else ""
        enabled_count = 0
        rows_html = []
        for r in rows:
            enabled = bool(r.get("enabled"))
            if enabled:
                enabled_count += 1
            ico = social_ui.icon(icon_map.get(r["slug"], "puzzle"), 20)
            badge = '<span class="x-pill green">运行中</span>' if enabled else '<span class="x-pill">已停用</span>'
            badge += '<span class="x-pill">内置</span>' if r.get("is_builtin") else '<span class="x-pill blue">上传</span>'
            action = ""
            if is_admin:
                new_val = "0" if enabled else "1"
                action = f'''<form method="post" action="/plugins/{esc(r["slug"])}/toggle"><input type="hidden" name="_csrf" value="{csrf}"><input type="hidden" name="enable" value="{new_val}"><button class="x-btn {'ghost' if enabled else 'primary'} sm" type="submit">{'停用' if enabled else '启用'}</button></form>'''
            rows_html.append(f'''<article class="x-plugin-row{' enabled' if enabled else ''}">
  <span class="x-plugin-ico{' on' if enabled else ''}">{ico}</span>
  <div class="x-plugin-main">
    <div class="x-plugin-title"><b>{esc(r["name"])}</b><code>{esc(r["slug"])} · v{esc(r["version"])}</code></div>
    <p class="x-plugin-desc">{esc(r["description"])}</p>
    <div class="x-plugin-meta">{badge}<span>by {esc(r["author"] or "匿名")}</span></div>
  </div>
  <div class="x-plugin-act">{action}</div>
</article>''')
        admin_box = ""
        if is_admin:
            admin_box = f'''<section class="x-form-sec x-theme-upload">
    <h2>上传插件 ZIP（仅管理员）</h2>
    <p class="x-muted">根目录需包含 <code>plugin.json</code> 与 <code>plugin.py</code>；上传后默认停用，确认代码安全后再启用。插件代码拥有站点 Python 运行权限。</p>
    <form method="post" action="/plugins/upload" enctype="multipart/form-data" class="x-upload-row">
      <input type="hidden" name="_csrf" value="{csrf}">
      <label class="x-file-pick"><input type="file" name="plugin_zip" accept=".zip,application/zip" required><span>{social_ui.icon("puzzle", 18)} 选择插件 ZIP</span></label>
      <button class="x-btn primary" type="submit">上传插件</button>
    </form>
  </section>'''
        tabs = f'<span class="x-tab active">全部 {len(rows)}</span><span class="x-tab">运行中 {enabled_count}</span><span class="x-tab">已停用 {len(rows) - enabled_count}</span>'
        dev_note = '''<details class="x-details x-plugin-dev"><summary>插件怎么写</summary>
<pre class="x-code">def register(api):
    api.add_filter("post_footer", my_footer, 20)   # 在文章底部追加内容
    api.add_route("/my-page", my_handler)           # 注册 /my-page 路由</pre>
<p class="x-muted">可用钩子：head_extra / post_footer / footer_extra / sidebar_widgets / content_filter。</p></details>'''
        body = _x_head("插件", f"已安装 {len(rows)} 个，其中 {enabled_count} 个正在运行。插件通过钩子接管页面细节，所有内置插件都能在后台一键启停。", back="/", tabs=tabs) + f'<div class="x-plugin-list">{"".join(rows_html)}</div>' + dev_note + admin_box
        self._x_render("插件", body, active="plugins")

    # ------------------------------------------------------------------ auth
    def _render_login(self, err: str = "", identifier: str = "", next_url: str = ""):
        err_html = f'<div class="flash err" role="alert"><span>!</span><div>{esc(err)}</div></div>' if err else ""
        body = f'''<div class="x-auth-wrap">
  <div class="x-auth-brand"><span class="x-auth-logo">琮</span><b>琮盉</b></div>
  <h1>登录琮盉</h1>
  <p class="x-auth-sub">用用户名或邮箱进入你的小站。</p>
  {err_html}
  <form method="post" action="/login" class="x-auth-form">
    <input type="hidden" name="next" value="{esc(next_url)}">
    <label class="x-field"><span>用户名或邮箱</span><input class="x-input" type="text" name="identifier" value="{esc(identifier)}" required autocomplete="username" placeholder="conghe 或 you@example.com"></label>
    <label class="x-field"><span>密码</span><input class="x-input" type="password" name="password" required autocomplete="current-password" placeholder="至少 8 位"></label>
    <button class="x-btn primary block lg" type="submit">登录</button>
  </form>
  <div class="x-auth-links"><a href="/register">没有账号？注册一个</a><span>·</span><a href="/explore">先随便逛逛</a></div>
</div>'''
        self._x_render("登录", body, active="", rail=False, hide_rail=True, main_class="x-auth-page")

    def _render_register(self, err: str = "", form: dict | None = None):
        f = form or {}
        if db.setting("allow_register", "1") != "1":
            body = '''<div class="x-auth-wrap"><div class="x-auth-brand"><span class="x-auth-logo">琮</span><b>琮盉</b></div><h1>注册暂时关闭</h1><p class="x-auth-sub">站长暂时关闭了新用户注册，仍可以游客身份阅读文章和今日热点。</p><div class="x-auth-links"><a href="/">返回首页</a><span>·</span><a href="/login">已有账号登录</a></div></div>'''
            return self._x_render("注册暂关闭", body, active="", rail=False, hide_rail=True, main_class="x-auth-page")
        err_html = f'<div class="flash err" role="alert"><span>!</span><div>{esc(err)}</div></div>' if err else ""
        body = f'''<div class="x-auth-wrap">
  <div class="x-auth-brand"><span class="x-auth-logo">盉</span><b>琮盉</b></div>
  <h1>创建账号</h1>
  <p class="x-auth-sub">几秒钟加入：主页、文章、私信、主题，还有每天更新的热点。</p>
  {err_html}
  <form method="post" action="/register" class="x-auth-form">
    <label class="x-field"><span>用户名</span><input class="x-input" type="text" name="username" value="{esc(f.get('username', ''))}" required minlength="3" maxlength="20" pattern="[A-Za-z0-9_]+" autocomplete="username" placeholder="3–20 位字母、数字或下划线"><small>登录用，注册后不能改</small></label>
    <label class="x-field"><span>显示名</span><input class="x-input" type="text" name="display_name" value="{esc(f.get('display_name', ''))}" required maxlength="30" placeholder="别人看到的名字"></label>
    <label class="x-field"><span>邮箱</span><input class="x-input" type="email" name="email" value="{esc(f.get('email', ''))}" required maxlength="120" placeholder="you@example.com"><small>用于登录，不会公开</small></label>
    <div class="x-form-grid2">
      <label class="x-field"><span>密码</span><input class="x-input" type="password" name="password" required minlength="8" autocomplete="new-password" placeholder="至少 8 位，含字母和数字"></label>
      <label class="x-field"><span>确认密码</span><input class="x-input" type="password" name="password2" required minlength="8" autocomplete="new-password"></label>
    </div>
    <button class="x-btn primary block lg" type="submit">注册</button>
  </form>
  <div class="x-auth-links"><a href="/login">已有账号？直接登录</a><span>·</span><span>注册即同意<a href="/post/community-rules-v1">社区规范</a></span></div>
</div>'''
        self._x_render("注册", body, active="", rail=False, hide_rail=True, main_class="x-auth-page")

    # ------------------------------------------------------------------ pulse (white flat)
    def _get_pulse(self):
        snap = _load_json(SNAPSHOT_PATH)
        if not snap:
            body = _x_head("今日热点", "首份快照还在路上。", back="/") + '<div class="x-empty"><h3>热点还在路上</h3><p>数据刷新完成后刷新本页即可。</p></div>'
            return self._x_render("今日热点", body, active="pulse", rail=True)
        status = _load_json(STATUS_PATH) or {}
        running = bool(status.get("running"))
        generated = str(snap.get("generated_at") or "").replace("T", " ")[:16]
        meta = snap.get("meta") or {}
        brief = snap.get("briefing") or {}
        weather = snap.get("weather") or {}
        cur = weather.get("current") or {}
        today = weather.get("today") or {}
        air = weather.get("air") or snap.get("air") or {}
        refresh_btn = f'<button class="x-btn ghost sm" id="pulseRefresh" data-running="{"1" if running else "0"}" type="button">{social_ui.icon("flame", 16)} {"刷新中…" if running else "刷新数据"}</button>'
        tabs = f'<span class="x-tab active">{esc(snap.get("date_cn") or "")} {esc(snap.get("weekday") or "")}</span><span class="x-tab">{int(meta.get("articles") or 0)} 篇情报</span><span class="x-tab">{int(meta.get("source_ok") or 0)}/{int(meta.get("source_total") or 0)} 信源在线</span>'
        body_parts = [_x_head("今日热点", f"更新于 {esc(generated)} · 自动汇总全网公开信息，仅供浏览；内容来自第三方，观点与本社区无关。", back="/", action=refresh_btn, tabs=tabs)]
        # briefing
        hl = brief.get("highlights") or []
        hl_html = "".join(f'<li><span class="x-brief-tag">{esc(h.get("tag") or "")}</span><span>{esc(h.get("text") or "")}</span></li>' for h in hl[:6])
        body_parts.append(f'''<section class="x-brief">
  <div class="x-brief-kicker">今日一句话</div>
  <h2>{esc(brief.get("headline") or "今天的信息已经整理好了")}</h2>
  {f'<p class="x-brief-sum">{esc(brief.get("summary") or "")}</p>' if brief.get("summary") else ''}
  {f'<ul class="x-brief-list">{hl_html}</ul>' if hl_html else ''}
</section>''')
        # weather + air
        if cur or today:
            def _num(v, suffix=""):
                try:
                    return f"{float(v):.0f}{suffix}" if float(v).is_integer() else f"{float(v):.1f}{suffix}"
                except Exception:
                    return "—"
            body_parts.append(f'''<section class="x-weather-strip">
  <div class="x-weather-now"><span class="x-weather-ico">{esc(str(cur.get("icon") or "☀️"))}</span><div><b>{_num(cur.get("temp"), "°")}</b><span>{esc(str(cur.get("condition") or ""))} · 体感 {_num(cur.get("feels_like"), "°")}</span></div></div>
  <div class="x-weather-item"><small>今天</small><b>{_num(today.get("min"), "°")} ~ {_num(today.get("max"), "°")}</b><span>{esc(str(today.get("condition") or ""))}</span></div>
  <div class="x-weather-item"><small>空气质量</small><b>{_num(air.get("aqi"))}</b><span>{esc(str(air.get("level") or "—"))}</span></div>
  <div class="x-weather-item"><small>风力 / 湿度</small><b>{esc(str(cur.get("wind_dir") or ""))} {esc(str(cur.get("wind_level") or "—"))} 级</b><span>湿度 {_num(cur.get("humidity"), "%")}</span></div>
  {f'<p class="x-weather-advice">{esc(weather.get("advice") or "")}</p>' if weather.get("advice") else ''}
</section>''')
        # hotlists with tabs
        hotlists = snap.get("hotlists") or []
        if hotlists:
            chips = "".join(f'<button type="button" class="x-chip{" active" if i == 0 else ""}" data-pulse-tab="hot-{esc(h.get("id"))}">{esc(h.get("name") or h.get("id"))}</button>' for i, h in enumerate(hotlists))
            panels = []
            for i, h in enumerate(hotlists):
                items = []
                for it in (h.get("items") or [])[:15]:
                    url = it.get("url") or "#"
                    extra = f'<span class="x-hot-extra">{esc(it.get("extra"))}</span>' if it.get("extra") else ""
                    comment = f'<span class="x-hot-comment">{esc(it.get("ai_comment"))}</span>' if it.get("ai_comment") else ""
                    items.append(f'''<li class="x-hot-item">
  <span class="x-hot-rank r{int(it.get("rank") or 0)}">{int(it.get("rank") or 0)}</span>
  <div class="x-hot-main"><a href="{esc(url)}" target="_blank" rel="noopener noreferrer nofollow">{esc(it.get("title") or "")}</a><div class="x-hot-sub">{extra}{comment}<span>{esc(it.get("heat") or "")}</span></div></div>
</li>''')
                panels.append(f'<div class="x-pulse-panel{" active" if i == 0 else ""}" data-pulse-panel="hot-{esc(h.get("id"))}"><ol class="x-hot-list">{"".join(items)}</ol></div>')
            body_parts.append(f'<section class="x-pulse-sec"><h2>全网热榜</h2><div class="x-chip-row x-pulse-tabs">{chips}</div>{"".join(panels)}</section>')
        # categories
        cats = snap.get("categories") or {}
        cat_keys = [k for k in ("politics", "world", "finance", "tech", "ai", "sports", "culture", "life", "education", "local") if k in cats]
        cat_keys += [k for k in cats if k not in cat_keys]
        if cat_keys:
            cat_chips = "".join(f'<button type="button" class="x-chip{" active" if i == 0 else ""}" data-pulse-tab="cat-{esc(k)}">{esc((cats[k].get("title") or k))}</button>' for i, k in enumerate(cat_keys))
            cat_panels = []
            for i, k in enumerate(cat_keys):
                c = cats[k] or {}
                its = []
                for it in (c.get("items") or [])[:12]:
                    aid = it.get("id") or ""
                    link = f"/pulse/read/{esc(aid)}" if aid else (it.get("url") or "#")
                    target = "" if aid else ' target="_blank" rel="noopener noreferrer nofollow"'
                    note = f'<p class="x-pulse-note">{esc(it.get("note") or "")}</p>' if it.get("note") else ""
                    its.append(f'''<li class="x-pulse-item">
  <a class="x-pulse-item-title" href="{link}"{target}>{esc(it.get("title") or "")}</a>
  {note}
  {f'<p class="x-pulse-sum">{esc(it.get("summary") or "")}</p>' if it.get("summary") else ''}
</li>''')
                cat_panels.append(f'<div class="x-pulse-panel{" active" if i == 0 else ""}" data-pulse-panel="cat-{esc(k)}"><ol class="x-pulse-items">{"".join(its)}</ol></div>')
            body_parts.append(f'<section class="x-pulse-sec"><h2>分类情报</h2><div class="x-chip-row x-pulse-tabs">{cat_chips}</div>{"".join(cat_panels)}</section>')
        # markets
        mk = snap.get("markets") or {}
        quotes = mk.get("quotes") or []
        if quotes:
            qrows = []
            for qv in quotes[:16]:
                try:
                    pct = float(qv.get("pct") or 0)
                except Exception:
                    pct = 0.0
                tone = "up" if pct > 0 else ("down" if pct < 0 else "")
                sign = "+" if pct > 0 else ""
                qrows.append(f'''<div class="x-quote-row"><span class="x-quote-name">{esc(qv.get("name") or "")}</span><span class="x-quote-val">{esc(str(qv.get("value") if qv.get("value") is not None else "—"))}</span><span class="x-quote-pct {tone}">{sign}{pct:.2f}%</span><small>{esc(qv.get("as_of") or "")}</small></div>''')
            note_html = '<p class="x-muted">' + esc(mk.get("note") or "") + '</p>' if mk.get("note") else ""
            body_parts.append('<section class="x-pulse-sec"><h2>行情速览</h2><div class="x-quote-grid">' + "".join(qrows) + '</div>' + note_html + '</section>')
        # on this day
        otd = snap.get("on_this_day") or []
        if otd:
            orows = "".join(f'<div class="x-otd-row"><b>{esc(str(o.get("year") or ""))}</b><span>{esc(o.get("title") or "")}</span></div>' for o in otd[:8])
            body_parts.append(f'<section class="x-pulse-sec"><h2>历史上的今天</h2><div class="x-otd">{orows}</div></section>')
        quote = snap.get("quote") or {}
        if quote.get("content"):
            body_parts.append(f'<section class="x-pulse-quote"><p>「{esc(quote.get("content"))}」</p><small>— {esc(quote.get("author") or "")}{("《" + esc(quote.get("origin") or "") + "》") if quote.get("origin") else ""}</small></section>')
        sources = snap.get("sources") or []
        if sources:
            ok = sum(1 for s in sources if s.get("status") == "ok")
            bad = [s.get("name") for s in sources if s.get("status") != "ok"]
            body_parts.append(f'<section class="x-pulse-foot"><b>{ok}/{len(sources)} 个信源在线</b>{("<span>暂时不可用：" + esc("、".join(str(x) for x in bad[:8])) + "</span>") if bad else "<span>所有信源都正常。</span>"}</section>')
        script = '''<script>
(function(){
  var tabs = document.querySelectorAll('[data-pulse-tab]');
  tabs.forEach(function(btn){
    btn.addEventListener('click', function(){
      var key = btn.getAttribute('data-pulse-tab');
      var sec = btn.closest('.x-pulse-sec');
      sec.querySelectorAll('[data-pulse-tab]').forEach(function(b){ b.classList.toggle('active', b === btn); });
      sec.querySelectorAll('[data-pulse-panel]').forEach(function(p){ p.classList.toggle('active', p.getAttribute('data-pulse-panel') === key); });
    });
  });
  var rf = document.getElementById('pulseRefresh');
  if (rf) rf.addEventListener('click', function(){
    rf.disabled = true; rf.textContent = '正在刷新…';
    fetch('/pulse/api/refresh', {method:'POST', headers:{'Accept':'application/json'}}).then(function(r){ return r.json(); }).then(function(d){
      if (d && d.ok) { setTimeout(function(){ location.reload(); }, 2500); }
      else { rf.disabled = false; rf.textContent = '已有刷新任务在跑'; }
    }).catch(function(){ rf.disabled = false; rf.textContent = '刷新失败，稍后再试'; });
  });
})();
</script>'''
        body_parts.append(script)
        self._x_render("今日热点", "".join(body_parts), active="pulse", rail=True)