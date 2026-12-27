import html
import db
from datetime import datetime

def _date(d):
    if not d:
        return ""
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    return str(d)[:10]

def handle_sitemap(ctx):
    site_url = ctx.get("site_url", "").rstrip("/")
    urls = [f'<url><loc>{site_url}/</loc><changefreq>hourly</changefreq><priority>1.0</priority></url>',
            f'<url><loc>{site_url}/pulse</loc><priority>0.8</priority></url>']
    for p in db.query("SELECT slug, updated_at FROM posts WHERE status='published' ORDER BY published_at DESC LIMIT 1000"):
        urls.append(f'<url><loc>{site_url}/post/{html.escape(p["slug"])}</loc><lastmod>{_date(p.get("updated_at"))}</lastmod><priority>0.8</priority></url>')
    for c in db.query("SELECT slug FROM categories"):
        urls.append(f'<url><loc>{site_url}/category/{html.escape(c["slug"])}</loc><priority>0.5</priority></url>')
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(urls) + "</urlset>"
    return 200, {"Content-Type": "application/xml; charset=utf-8"}, xml.encode("utf-8")

def register(api):
    api.add_route("/sitemap.xml", handle_sitemap)
