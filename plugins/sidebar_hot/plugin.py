import html
import db

def sidebar_widgets(widgets, **ctx):
    rows = db.query(
        """SELECT p.title, p.slug, p.views, u.display_name AS author_name
           FROM posts p JOIN users u ON u.id=p.user_id
           WHERE p.status='published' ORDER BY p.views DESC, p.published_at DESC LIMIT 6"""
    )
    if not rows:
        return widgets
    items = []
    for i, r in enumerate(rows, 1):
        items.append(
            f'<a class="side-hot-item" href="/post/{html.escape(r["slug"])}">'
            f'<span class="sh-rank">{i:02d}</span><span class="sh-title">{html.escape(r["title"])}</span>'
            f'<span class="sh-views">{int(r["views"] or 0)}</span></a>'
        )
    widgets = list(widgets or [])
    widgets.append(
        '<section class="card side-card"><div class="side-title">🔥 热门文章 <small>HOT BY PLUGIN</small></div>'
        f'<div class="side-hot-list">{"".join(items)}</div></section>'
    )
    return widgets

def register(api):
    api.add_filter("sidebar_widgets", sidebar_widgets, 20)
