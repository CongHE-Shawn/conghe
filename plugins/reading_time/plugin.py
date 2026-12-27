def post_footer(value, post=None, user=None, **ctx):
    if not post:
        return value
    text = (post.get("content") or "") + " " + (post.get("title") or "")
    words = len(text.strip())
    minutes = max(1, round(words / 380))
    return (value or "") + f'<div class="meta-strip">📖 预计阅读 {minutes} 分钟 · 约 {words} 字 · 由 {post.get("author_name", "匿名")} 发布</div>'

def register(api):
    api.add_filter("post_footer", post_footer, 10)
