import html
import db
from email.utils import formatdate
from datetime import datetime

def _rfc(datev):
    if not datev:
        return formatdate()
    if isinstance(datev, datetime):
        return formatdate(datev.timestamp())
    return formatdate()

def handle_feed(ctx):
    site = ctx.get("site") or {}
    site_url = ctx.get("site_url", "").rstrip("/")
    posts = db.query(
        """SELECT p.title, p.slug, p.excerpt, p.content, p.published_at, u.display_name AS author_name, c.name AS category_name
           FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN categories c ON c.id=p.category_id
           WHERE p.status='published' ORDER BY p.published_at DESC LIMIT 30"""
    )
    items = []
    for p in posts:
        desc = p.get("excerpt") or (p.get("content") or "")[:200]
        items.append(
            f'<item><title>{html.escape(p["title"])}</title><link>{site_url}/post/{html.escape(p["slug"])}</link>'
            f'<guid isPermaLink="true">{site_url}/post/{html.escape(p["slug"])}</guid>'
            f'<pubDate>{_rfc(p.get("published_at"))}</pubDate><dc:creator>{html.escape(p.get("author_name") or "")}</dc:creator>'
            f'<category>{html.escape(p.get("category_name") or "未分类")}</category>'
            f'<description><![CDATA[{desc}]]></description></item>'
        )
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>'
           f'<title>{html.escape(site.get("site_name") or "琮盉")}</title>'
           f'<link>{site_url}/</link><description>{html.escape(site.get("site_description") or "")}</description>'
           f'<language>zh-CN</language><lastBuildDate>{formatdate()}</lastBuildDate>{"".join(items)}</channel></rss>')
    return 200, {"Content-Type": "application/rss+xml; charset=utf-8"}, xml.encode("utf-8")

def register(api):
    api.add_route("/feed", handle_feed)
