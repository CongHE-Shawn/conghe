import html

def head_extra(value, **ctx):
    page = ctx.get("page") or {}
    esc = html.escape
    title = page.get("title") or ""
    desc = (page.get("description") or "")[:220]
    keywords = page.get("keywords") or ""
    url = page.get("url") or ""
    image = page.get("image") or ""
    tags = []
    if desc:
        tags.append(f'<meta name="description" content="{esc(desc)}">')
        tags.append(f'<meta property="og:description" content="{esc(desc)}">')
    if keywords:
        tags.append(f'<meta name="keywords" content="{esc(keywords)}">')
    tags.append(f'<meta property="og:title" content="{esc(title)}">')
    tags.append('<meta property="og:type" content="website">')
    if url:
        tags.append(f'<link rel="canonical" href="{esc(url)}">')
        tags.append(f'<meta property="og:url" content="{esc(url)}">')
    if image:
        tags.append(f'<meta property="og:image" content="{esc(image)}">')
    tags.append('<meta name="twitter:card" content="summary_large_image">')
    return (value or "") + "\n" + "\n".join(tags)

def register(api):
    api.add_filter("head_extra", head_extra, 10)
