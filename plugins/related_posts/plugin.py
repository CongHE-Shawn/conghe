import html
import db

def post_footer(value, post=None, user=None, **ctx):
    if not post:
        return value
    rows = db.query(
        """SELECT p.id, p.title, p.slug, p.excerpt, p.views, p.cover, u.display_name AS author_name, u.username AS author_username,
                  c.name AS category_name, c.color AS category_color
           FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
           WHERE p.status='published' AND p.id<>%s AND p.category_id<=>%s
           ORDER BY p.views DESC, p.published_at DESC LIMIT 4""",
        (post.get("id"), post.get("category_id")),
    )
    if len(rows) < 2 and post.get("id"):
        rows = db.query(
            """SELECT p.id, p.title, p.slug, p.excerpt, p.views, p.cover, u.display_name AS author_name, u.username AS author_username,
                      c.name AS category_name, c.color AS category_color
               FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
               WHERE p.status='published' AND p.id<>%s ORDER BY p.published_at DESC LIMIT 4""",
            (post.get("id"),),
        )
    if not rows:
        return value
    cards = []
    for r in rows:
        color = html.escape(str(r.get("category_color") or "#42e8ff"))
        cards.append(
            f'<a class="related-card" href="/post/{html.escape(r["slug"])}">'
            f'<span class="rc-dot" style="background:{color}"></span>'
            f'<span class="rc-title">{html.escape(r["title"])}</span>'
            f'<span class="rc-meta">{html.escape(r.get("author_name") or "")} · {int(r.get("views") or 0)} 阅读</span></a>'
        )
    block = ('<section class="related-box"><div class="section-mini-head">相关阅读 <small>RELATED BY PLUGIN</small></div>'
             f'<div class="related-grid">{"".join(cards)}</div></section>')
    return (value or "") + block

def register(api):
    api.add_filter("post_footer", post_footer, 30)
