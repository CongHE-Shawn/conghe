#!/usr/bin/env python3
"""Today Pulse data collector.

A dependency-free Python 3.11 pipeline that pulls today's weather, markets,
headlines, trending lists, local news, open-source signals and daily extras,
then asks a local Ollama model (huihui_ai/qwen3-abliterated:0.6b by default) to write a lively brief.
"""
from __future__ import annotations

import concurrent.futures
import gzip
import hashlib
import html
import json
import os
import re
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
HISTORY_DIR = DATA_DIR / "history"
LOG_DIR = BASE_DIR / "logs"
SNAPSHOT_PATH = DATA_DIR / "snapshot.json"
STATUS_PATH = DATA_DIR / "status.json"
WALLPAPER_PATH = DATA_DIR / "wallpaper.jpg"
LOG_PATH = LOG_DIR / "refresh.log"

TZ = ZoneInfo("Asia/Shanghai")
CITY = {"name": "天津", "en": "Tianjin", "lat": 39.0842, "lon": 117.2009}
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "huihui_ai/qwen3-abliterated:0.6b")

UA_DESKTOP = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": UA_DESKTOP,
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
}

# Keep the public dashboard free of content that would violate safety policies.
SENSITIVE_PATTERNS = [
    "六四", "天安门事件", "法轮功", "台独", "藏独", "疆独", "港独",
    "反送中", "占中", "习近平下台", "打倒", "独裁", "暴政", "退党", "活摘",
]

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
WEEKDAY_FULL_CN = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]

WMO = {
    0: ("晴", "☀️"), 1: ("大致晴朗", "🌤️"), 2: ("多云", "⛅"), 3: ("阴", "☁️"),
    45: ("雾", "🌫️"), 48: ("冻雾", "🌫️"),
    51: ("轻微毛毛雨", "🌦️"), 53: ("毛毛雨", "🌦️"), 55: ("较强毛毛雨", "🌦️"),
    56: ("冻毛毛雨", "🌧️"), 57: ("强冻毛毛雨", "🌧️"),
    61: ("小雨", "🌦️"), 63: ("中雨", "🌧️"), 65: ("大雨", "🌧️"),
    66: ("冻雨", "🌧️"), 67: ("强冻雨", "🌧️"),
    71: ("小雪", "🌨️"), 73: ("中雪", "🌨️"), 75: ("大雪", "❄️"), 77: ("雪粒", "🌨️"),
    80: ("阵雨", "🌦️"), 81: ("较强阵雨", "🌧️"), 82: ("强阵雨", "⛈️"),
    85: ("阵雪", "🌨️"), 86: ("强阵雪", "❄️"),
    95: ("雷暴", "⛈️"), 96: ("雷暴伴冰雹", "⛈️"), 99: ("强雷暴伴冰雹", "⛈️"),
}

CATEGORY_META = {
    "politics": {"title": "时政要闻", "en": "POLITICS", "icon": "🏛️", "color": "#ff9b6a"},
    "world": {"title": "国际视野", "en": "WORLD", "icon": "🌍", "color": "#63b3ff"},
    "finance": {"title": "财经商业", "en": "BUSINESS", "icon": "📈", "color": "#ffd166"},
    "tech": {"title": "科技前线", "en": "TECH", "icon": "⚡", "color": "#39e6ff"},
    "ai": {"title": "AI 与开源", "en": "AI / OPEN SOURCE", "icon": "🤖", "color": "#b794ff"},
    "sports": {"title": "体育赛场", "en": "SPORTS", "icon": "🏅", "color": "#7dffb2"},
    "culture": {"title": "文娱放映厅", "en": "CULTURE", "icon": "🎬", "color": "#ff82ba"},
    "life": {"title": "健康生活", "en": "LIFE", "icon": "🫀", "color": "#5cf2cf"},
    "education": {"title": "教育成长", "en": "EDUCATION", "icon": "🎓", "color": "#ffbd73"},
    "local": {"title": "天津本地", "en": "TIANJIN LOCAL", "icon": "📍", "color": "#4de3c1"},
}
CATEGORY_ORDER = [
    "politics", "world", "finance", "tech", "ai",
    "sports", "culture", "life", "education", "local",
]

FEEDS = [
    {"id": "chinanews_china", "name": "中国新闻网·国内", "url": "https://www.chinanews.com.cn/rss/china.xml", "category": "politics", "limit": 8, "max_age": 48},
    {"id": "chinanews_scroll", "name": "中国新闻网·即时", "url": "https://www.chinanews.com.cn/rss/scroll-news.xml", "category": "politics", "limit": 6, "max_age": 36},
    {"id": "chinanews_world", "name": "中国新闻网·国际", "url": "https://www.chinanews.com.cn/rss/world.xml", "category": "world", "limit": 8, "max_age": 48},
    {"id": "un_zh", "name": "联合国新闻·中文", "url": "https://news.un.org/feed/subscribe/zh/news/all/rss.xml", "category": "world", "limit": 4, "max_age": 72},
    {"id": "chinanews_finance", "name": "中国新闻网·财经", "url": "https://www.chinanews.com.cn/rss/finance.xml", "category": "finance", "limit": 8, "max_age": 48},
    {"id": "jiemian", "name": "界面新闻", "url": "https://a.jiemian.com/index.php?m=article&a=rss", "category": "finance", "limit": 5, "max_age": 48},
    {"id": "huxiu", "name": "虎嗅", "url": "https://www.huxiu.com/rss/0.xml", "category": "finance", "limit": 5, "max_age": 48},
    {"id": "ithome", "name": "IT之家", "url": "https://www.ithome.com/rss/", "category": "tech", "limit": 9, "max_age": 36},
    {"id": "ifanr", "name": "爱范儿", "url": "https://www.ifanr.com/feed", "category": "tech", "limit": 5, "max_age": 48},
    {"id": "sspai", "name": "少数派", "url": "https://sspai.com/feed", "category": "tech", "limit": 4, "max_age": 72},
    {"id": "solidot", "name": "Solidot", "url": "https://www.solidot.org/index.rss", "category": "ai", "limit": 5, "max_age": 48},
    {"id": "oschina", "name": "开源中国", "url": "https://www.oschina.net/news/rss", "category": "ai", "limit": 5, "max_age": 48},
    {"id": "hackernews", "name": "Hacker News", "url": "https://hnrss.org/frontpage", "category": "ai", "limit": 6, "max_age": 36},
    {"id": "arxiv_ai", "name": "arXiv cs.AI", "url": "https://export.arxiv.org/api/query?search_query=cat:cs.AI&sortBy=submittedDate&sortOrder=descending&max_results=8", "category": "ai", "limit": 4, "max_age": 96},
    {"id": "chinanews_sports", "name": "中国新闻网·体育", "url": "https://www.chinanews.com.cn/rss/sports.xml", "category": "sports", "limit": 9, "max_age": 48},
    {"id": "chinanews_health", "name": "中国新闻网·健康", "url": "https://www.chinanews.com.cn/rss/health.xml", "category": "life", "limit": 7, "max_age": 48},
    {"id": "chinanews_life", "name": "中国新闻网·生活", "url": "https://www.chinanews.com.cn/rss/life.xml", "category": "life", "limit": 4, "max_age": 48},
    {"id": "chinanews_edu", "name": "中国新闻网·教育", "url": "https://www.chinanews.com.cn/rss/edu.xml", "category": "education", "limit": 7, "max_age": 48},
]

HOTLIST_META = {
    "toutiao": {"name": "头条热榜", "en": "TOUTIAO", "icon": "🔥", "color": "#ff6b7d"},
    "baidu": {"name": "百度热搜", "en": "BAIDU", "icon": "🔎", "color": "#5b9dff"},
    "zhihu": {"name": "知乎热榜", "en": "ZHIHU", "icon": "💬", "color": "#4aa8ff"},
    "bilibili": {"name": "B站热门", "en": "BILIBILI", "icon": "📺", "color": "#ff85c0"},
    "github": {"name": "GitHub 趋势", "en": "GITHUB", "icon": "🐙", "color": "#b392ff"},
}


# --------------------------------------------------------------------------- #
# Basic helpers
# --------------------------------------------------------------------------- #
def now_local() -> datetime:
    return datetime.now(TZ)


def iso(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ).isoformat(timespec="seconds")


def log(message: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    line = f"[{now_local().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line, flush=True)
    try:
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def write_status(state: str, stage: str, progress: int, message: str, **extra: Any) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "state": state,
        "stage": stage,
        "progress": max(0, min(100, int(progress))),
        "message": message,
        "updated_at": iso(now_local()),
    }
    payload.update(extra)
    tmp = STATUS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATUS_PATH)


def atomic_json_dump(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def clean_text(value: Any, limit: int = 0) -> str:
    if value is None:
        return ""
    s = str(value)
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    # Inline tags (e.g. search <em>天</em><em>津</em>) must not split CJK words.
    s = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", s)
    if limit and len(s) > limit:
        s = shorten(s, limit)
    return s


def clean_title(value: Any, limit: int = 130) -> str:
    s = clean_text(value)
    if not s:
        return ""
    # Some Chinanews search rows arrive as "['title']" strings.
    if (s.startswith("['") or s.startswith('["')) and (s.endswith("']") or s.endswith('"]')):
        s = s[2:-2]
    s = s.strip("[]'\" ")
    s = re.sub(r"\s+", " ", s).strip()
    return shorten(s, limit) if len(s) > limit else s


def shorten(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    window = text[:limit]
    cut = max(window.rfind("。"), window.rfind("！"), window.rfind("？"), window.rfind("；"), window.rfind("，"))
    if cut >= int(limit * 0.62):
        return window[: cut + 1].rstrip("，；") + ("…" if window[cut] not in "。！？" else "")
    return window.rstrip("，；、 ") + "…"


def norm_title(title: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (title or "").lower())


def is_sensitive(text: str) -> bool:
    low = (text or "").lower()
    return any(p in low for p in SENSITIVE_PATTERNS)


def fmt_hot(value: Any) -> str:
    try:
        num = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return str(value or "")
    if num >= 100_000_000:
        return f"{num / 100_000_000:.1f}".rstrip("0").rstrip(".") + "亿"
    if num >= 10_000:
        return f"{num / 10_000:.1f}".rstrip("0").rstrip(".") + "万"
    return f"{int(num):,}"


def fmt_num(value: float) -> str:
    return f"{value:,.2f}"


def parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.astimezone(TZ) if value.tzinfo else value.replace(tzinfo=TZ)
    s = str(value).strip()
    if not s:
        return None
    # RFC 2822 (RSS)
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(s)
        if dt:
            return dt.astimezone(TZ) if dt.tzinfo else dt.replace(tzinfo=TZ)
    except Exception:
        pass
    # ISO 8601, including Z suffix
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.astimezone(TZ) if dt.tzinfo else dt.replace(tzinfo=TZ)
    except Exception:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M",
        "%Y-%m-%d", "%Y/%m/%d", "%Y%m%d%H%M%S", "%Y%m%d",
    ):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    return None


def time_label(dt: datetime | None, now: datetime) -> str:
    if not dt:
        return ""
    dt = dt.astimezone(TZ)
    delta_days = (now.date() - dt.date()).days
    if delta_days == 0:
        return f"今日 {dt.strftime('%H:%M')}"
    if delta_days == 1:
        return f"昨日 {dt.strftime('%H:%M')}"
    if 0 < delta_days < 7:
        return f"{dt.strftime('%m-%d %H:%M')}"
    return dt.strftime("%m-%d")


def http_fetch(url: str, timeout: float = 16, headers: dict[str, str] | None = None, retries: int = 2) -> bytes:
    hdrs = dict(DEFAULT_HEADERS)
    if headers:
        hdrs.update(headers)
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return raw
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < retries:
                time.sleep(0.7 * (attempt + 1))
    raise RuntimeError(f"fetch failed: {type(last_error).__name__}: {last_error}")


def http_text(url: str, timeout: float = 16, headers: dict[str, str] | None = None, encoding: str | None = None, retries: int = 2) -> str:
    raw = http_fetch(url, timeout=timeout, headers=headers, retries=retries)
    if encoding:
        return raw.decode(encoding, "replace")
    return raw.decode("utf-8", "replace")


def stat(source_id: str, name: str, kind: str, status: str, count: int = 0, ms: int = 0, error: str = "") -> dict[str, Any]:
    return {
        "id": source_id, "name": name, "kind": kind, "status": status,
        "count": count, "ms": ms, "error": error[:180] if error else "",
    }


def article(url: str, title: Any, summary: Any, source: str, published: datetime | None,
            category: str, now: datetime, **extra: Any) -> dict[str, Any] | None:
    t = clean_title(title)
    if not t:
        return None
    desc = clean_text(summary)
    if is_sensitive(t) or is_sensitive(desc):
        return None
    item = {
        "id": hashlib.sha1((url or t).encode("utf-8", "ignore")).hexdigest()[:12],
        "title": t,
        "summary": shorten(desc, 170) if desc else "",
        "url": url or "",
        "source": source,
        "published": iso(published),
        "time_label": time_label(published, now),
        "category": category,
    }
    item.update(extra)
    return item


# --------------------------------------------------------------------------- #
# RSS / Atom feeds
# --------------------------------------------------------------------------- #
def parse_feed_items(raw: bytes, cfg: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    root = ET.fromstring(raw)
    rss_items = root.findall(".//item")
    atom_ns = "{http://www.w3.org/2005/Atom}"
    atom_items = root.findall(f".//{atom_ns}entry")
    is_atom = bool(atom_items and not rss_items)
    entries = atom_items if is_atom else rss_items
    out: list[dict[str, Any]] = []
    max_age = float(cfg.get("max_age", 48))

    for entry in entries:
        if is_atom:
            title = entry.findtext(f"{atom_ns}title") or ""
            summary = entry.findtext(f"{atom_ns}summary") or entry.findtext(f"{atom_ns}content") or ""
            published_raw = entry.findtext(f"{atom_ns}published") or entry.findtext(f"{atom_ns}updated") or ""
            link = ""
            for ln in entry.findall(f"{atom_ns}link"):
                href = ln.attrib.get("href", "")
                if ln.attrib.get("rel", "alternate") == "alternate" and href:
                    link = href
                    break
            if not link:
                link = entry.findtext(f"{atom_ns}id") or ""
        else:
            title = entry.findtext("title") or ""
            summary = (
                entry.findtext("description")
                or entry.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
                or ""
            )
            published_raw = (
                entry.findtext("pubDate")
                or entry.findtext("{http://purl.org/dc/elements/1.1/}date")
                or ""
            )
            link = (entry.findtext("link") or "").strip()
            if not link:
                guid = (entry.findtext("guid") or "").strip()
                if guid.startswith("http"):
                    link = guid

        if cfg["source"] == "Hacker News" and "Article URL:" in str(summary):
            summary = ""
        published = parse_dt(published_raw)
        if not published:
            continue
        age_hours = (now - published).total_seconds() / 3600
        if age_hours > max_age or age_hours < -24:
            continue
        item = article(
            link.strip(), title, summary, cfg["source"], published, cfg["category"], now,
            feed_id=cfg["id"],
        )
        if item:
            out.append(item)
    out.sort(key=lambda x: x.get("published") or "", reverse=True)
    return out[: int(cfg.get("limit", 10))]


def fetch_feed(cfg: dict[str, Any], now: datetime) -> tuple[list[dict[str, Any]] | None, dict[str, Any]]:
    c = dict(cfg)
    c["source"] = cfg["name"]
    t0 = time.time()
    try:
        raw = http_fetch(cfg["url"], timeout=18)
        items = parse_feed_items(raw, c, now)
        elapsed = int((time.time() - t0) * 1000)
        status = "ok" if items else "empty"
        if items:
            log(f"feed {cfg['id']}: {len(items)} items in {elapsed}ms")
        else:
            log(f"feed {cfg['id']}: no fresh items ({elapsed}ms)")
        return items, stat(cfg["id"], cfg["name"], "RSS", status, len(items or []), elapsed)
    except Exception as exc:  # noqa: BLE001
        elapsed = int((time.time() - t0) * 1000)
        log(f"feed {cfg['id']} FAILED: {exc}")
        return None, stat(cfg["id"], cfg["name"], "RSS", "error", 0, elapsed, str(exc))


# --------------------------------------------------------------------------- #
# Special sources: local, hotlists, culture, markets, weather, extras
# --------------------------------------------------------------------------- #
def fetch_local_tianjin(now: datetime) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    url = "https://sou.chinanews.com.cn/search.do?q=" + urllib.parse.quote("天津")
    try:
        text = http_text(url, timeout=18)
        m = re.search(r"var\s+docArr\s*=\s*(\[.*?\]);", text, re.S)
        if not m:
            raise RuntimeError("docArr not found")
        docs = json.loads(m.group(1))
        items: list[dict[str, Any]] = []
        for d in docs:
            title = clean_title(d.get("title") or "")
            summary = clean_text(d.get("content_without_tag") or "")
            if "天津" not in title and "天津" not in summary[:120]:
                continue
            published = parse_dt(d.get("pubtime") or d.get("createtime"))
            if published and (now - published).total_seconds() / 3600 > 72:
                continue
            item = article(
                d.get("url") or "", title, summary, "中国新闻网·天津", published,
                "local", now, feed_id="local_tianjin",
            )
            if item:
                items.append(item)
            if len(items) >= 8:
                break
        ms = int((time.time() - t0) * 1000)
        log(f"local tianjin: {len(items)} items in {ms}ms")
        return items, stat("local_tianjin", "中新网搜索·天津", "SEARCH", "ok" if items else "empty", len(items), ms)
    except Exception as exc:  # noqa: BLE001
        ms = int((time.time() - t0) * 1000)
        log(f"local tianjin FAILED: {exc}")
        return [], stat("local_tianjin", "中新网搜索·天津", "SEARCH", "error", 0, ms, str(exc))


def fetch_hot_toutiao() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    url = "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc"
    try:
        data = json.loads(http_fetch(url, timeout=15))
        rows = []
        for item in data.get("data", []):
            title = clean_title(item.get("Title"))
            if not title or is_sensitive(title):
                continue
            rows.append({
                "rank": len(rows) + 1,
                "title": title,
                "heat": fmt_hot(item.get("HotValue")),
                "url": item.get("Url") or "",
                "extra": clean_text(item.get("LabelDesc") or ""),
                "summary": "",
            })
            if len(rows) >= 12:
                break
        ms = int((time.time() - t0) * 1000)
        return rows, stat("hot_toutiao", "头条热榜", "HOT", "ok" if rows else "empty", len(rows), ms)
    except Exception as exc:  # noqa: BLE001
        return [], stat("hot_toutiao", "头条热榜", "HOT", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_hot_baidu() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    url = "https://top.baidu.com/board?tab=realtime"
    try:
        text = http_text(url, timeout=15)
        m = re.search(r"<!--s-data:(.*?)-->", text, re.S)
        if not m:
            raise RuntimeError("s-data not found")
        data = json.loads(m.group(1))
        content = data["data"]["cards"][0].get("content", [])
        rows = []
        for item in content:
            title = clean_title(item.get("word"))
            if not title or is_sensitive(title):
                continue
            desc = clean_text(item.get("desc") or "")
            if is_sensitive(desc):
                desc = ""
            rows.append({
                "rank": len(rows) + 1,
                "title": title,
                "heat": fmt_hot(item.get("hotScore")),
                "url": item.get("url") or item.get("rawUrl") or "",
                "extra": clean_text(item.get("hotTag") or ""),
                "summary": shorten(desc, 110),
            })
            if len(rows) >= 12:
                break
        return rows, stat("hot_baidu", "百度热搜", "HOT", "ok" if rows else "empty", len(rows), int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return [], stat("hot_baidu", "百度热搜", "HOT", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_hot_zhihu() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    url = "https://api.zhihu.com/topstory/hot-lists/total?limit=20"
    try:
        data = json.loads(http_fetch(url, timeout=15))
        rows = []
        for item in data.get("data", []):
            target = item.get("target") or {}
            title = clean_title(target.get("title"))
            if not title or is_sensitive(title):
                continue
            qid = target.get("id")
            if target.get("type") == "question" and qid:
                link = f"https://www.zhihu.com/question/{qid}"
            else:
                link = target.get("url") or ""
            rows.append({
                "rank": len(rows) + 1,
                "title": title,
                "heat": clean_text(item.get("detail_text") or "").replace(" ", ""),
                "url": link,
                "extra": "",
                "summary": shorten(clean_text(target.get("excerpt") or ""), 110),
            })
            if len(rows) >= 12:
                break
        return rows, stat("hot_zhihu", "知乎热榜", "HOT", "ok" if rows else "empty", len(rows), int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return [], stat("hot_zhihu", "知乎热榜", "HOT", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_bilibili_popular() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    url = "https://api.bilibili.com/x/web-interface/popular?ps=20&pn=1"
    try:
        data = json.loads(http_fetch(url, timeout=15))
        rows = []
        for v in (data.get("data") or {}).get("list", []):
            title = clean_title(v.get("title"))
            if not title or is_sensitive(title):
                continue
            stat_view = (v.get("stat") or {}).get("view") or 0
            bvid = v.get("bvid") or ""
            link = f"https://www.bilibili.com/video/{bvid}" if bvid else (v.get("short_link_v2") or v.get("short_link") or "")
            owner = clean_text((v.get("owner") or {}).get("name") or "")
            desc = clean_text(v.get("desc") or "")
            rows.append({
                "rank": len(rows) + 1,
                "title": title,
                "heat": fmt_hot(stat_view) + "播放",
                "url": link,
                "extra": owner,
                "summary": shorten(desc, 100),
                "views": stat_view,
                "owner": owner,
                "bvid": bvid,
            })
            if len(rows) >= 12:
                break
        return rows, stat("hot_bilibili", "B站热门", "HOT", "ok" if rows else "empty", len(rows), int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return [], stat("hot_bilibili", "B站热门", "HOT", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_github_trending() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    url = "https://github.com/trending?since=daily"
    try:
        text = http_text(url, timeout=25)
        blocks = re.findall(r'<article class="Box-row">(.*?)</article>', text, re.S)
        rows = []
        for block in blocks:
            m_repo = re.search(r'<h2[^>]*>.*?href="/([^"/]+/[^"/]+)"', block, re.S)
            if not m_repo:
                continue
            repo = m_repo.group(1).strip()
            if is_sensitive(repo):
                continue
            m_desc = re.search(r'<p[^>]*class="[^"]*col-9[^"]*"[^>]*>(.*?)</p>', block, re.S)
            desc = clean_text(m_desc.group(1)) if m_desc else ""
            if is_sensitive(desc):
                desc = ""
            m_lang = re.search(r'itemprop="programmingLanguage">([^<]+)<', block)
            lang = clean_text(m_lang.group(1)) if m_lang else ""
            m_today = re.search(r'([\d,]+)\s+stars?\s+today', block)
            stars_today = int(m_today.group(1).replace(",", "")) if m_today else 0
            m_total = re.search(r'href="/' + re.escape(repo) + r'/stargazers"[^>]*>.*?</svg>\s*([\d,]+)', block, re.S)
            if not m_total:
                m_total = re.search(r'([\d,]+)\s*</a>\s*<a[^>]*forks', block, re.S)
            rows.append({
                "rank": len(rows) + 1,
                "title": repo,
                "heat": (f"+{stars_today:,} stars" if stars_today else "trending"),
                "url": f"https://github.com/{repo}",
                "extra": lang,
                "summary": shorten(desc, 120),
            })
            if len(rows) >= 10:
                break
        return rows, stat("hot_github", "GitHub 趋势", "HOT", "ok" if rows else "empty", len(rows), int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return [], stat("hot_github", "GitHub 趋势", "HOT", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_douban_hot() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    url = (
        "https://movie.douban.com/j/search_subjects?"
        + urllib.parse.urlencode({"type": "movie", "tag": "热门", "page_limit": 12, "page_start": 0})
    )
    try:
        data = json.loads(http_fetch(url, timeout=15))
        rows = []
        for subj in data.get("subjects", []):
            title = clean_title(subj.get("title"))
            if not title or is_sensitive(title):
                continue
            rate = str(subj.get("rate") or "暂无")
            rows.append({
                "id": hashlib.sha1((subj.get("url") or title).encode()).hexdigest()[:12],
                "title": title,
                "summary": f"豆瓣实时热门电影 · 评分 {rate}" if rate != "暂无" else "豆瓣实时热门电影",
                "url": subj.get("url") or "",
                "source": "豆瓣电影",
                "published": None,
                "time_label": "实时热门",
                "category": "culture",
                "kind": "movie",
                "rating": rate,
            })
            if len(rows) >= 6:
                break
        return rows, stat("douban_hot", "豆瓣热门电影", "JSON", "ok" if rows else "empty", len(rows), int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return [], stat("douban_hot", "豆瓣热门电影", "JSON", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_market_quotes(now: datetime) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    symbols = ["sh000001", "sz399001", "sz399006", "sh000300", "hkHSI", "usDJI", "usIXIC", "usINX"]
    groups = {
        "sh000001": "CN", "sz399001": "CN", "sz399006": "CN", "sh000300": "CN",
        "hkHSI": "HK", "usDJI": "US", "usIXIC": "US", "usINX": "US",
    }
    names = {
        "sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指", "sh000300": "沪深300",
        "hkHSI": "恒生指数", "usDJI": "道琼斯", "usIXIC": "纳斯达克", "usINX": "标普500",
    }
    url = "https://qt.gtimg.cn/q=" + ",".join(symbols)
    try:
        text = http_text(url, timeout=15, encoding="gb18030")
        rows: list[dict[str, Any]] = []
        for sym in symbols:
            m = re.search(rf'v_{re.escape(sym)}="([^"]*)"', text)
            if not m or not m.group(1):
                continue
            p = m.group(1).split("~")
            if len(p) < 33:
                continue
            try:
                value = float(p[3])
                prev_close = float(p[4])
            except (ValueError, IndexError):
                continue
            pct = p[32] if len(p) > 32 and p[32] else ""
            change = p[31] if len(p) > 31 and p[31] else ""
            try:
                pct_f = float(pct) if pct not in ("", "--") else round((value - prev_close) / prev_close * 100, 2)
            except ValueError:
                pct_f = round((value - prev_close) / prev_close * 100, 2)
            try:
                change_f = float(change) if change not in ("", "--") else round(value - prev_close, 2)
            except ValueError:
                change_f = round(value - prev_close, 2)
            ts_raw = p[30] if len(p) > 30 else ""
            ts = parse_dt(ts_raw)
            as_of = ts.strftime("%m-%d %H:%M") if ts else ""
            rows.append({
                "symbol": sym,
                "name": names.get(sym, clean_title(p[1])),
                "value": round(value, 2),
                "prev_close": round(prev_close, 2),
                "change": round(change_f, 2),
                "pct": round(pct_f, 2),
                "as_of": as_of,
                "group": groups.get(sym, "OTHER"),
            })
        weekend = now.weekday() >= 5
        note = "周末休市 · 展示最近收盘价" if weekend else "最新交易快照 · 周末自动顺延"
        rows.sort(key=lambda x: symbols.index(x["symbol"]))
        return rows, stat("market_quotes", "腾讯行情·全球指数", "QUOTE", "ok" if rows else "empty", len(rows), int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return [], stat("market_quotes", "腾讯行情·全球指数", "QUOTE", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_gold_assets(now: datetime) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    assets: list[dict[str, Any]] = []
    errors: list[str] = []
    for sym, name, unit in [
        ("XAU", "黄金现货", "美元/盎司"),
        ("XAG", "白银现货", "美元/盎司"),
        ("BTC", "比特币", "美元/枚"),
    ]:
        try:
            d = json.loads(http_fetch(f"https://api.gold-api.com/price/{sym}", timeout=12, retries=1))
            updated = parse_dt(d.get("updatedAt"))
            assets.append({
                "symbol": sym, "name": name, "value": round(float(d["price"]), 2),
                "unit": unit, "as_of": updated.strftime("%m-%d %H:%M") if updated else "",
            })
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{sym}: {str(exc)[:60]}")
    # WTI crude from Sina futures (best effort, price only).
    try:
        text = http_text("https://hq.sinajs.cn/list=hf_CL", timeout=10,
                         headers={"Referer": "https://finance.sina.com.cn/"}, encoding="gb18030", retries=1)
        m = re.search(r'hq_str_hf_CL="([^"]*)"', text)
        if m and m.group(1):
            p = m.group(1).split(",")
            if len(p) > 13:
                assets.append({
                    "symbol": "CL", "name": "WTI 原油", "value": round(float(p[0]), 2),
                    "unit": "美元/桶", "as_of": f"{p[12][5:]} {p[6][:5]}".strip(),
                })
    except Exception as exc:  # noqa: BLE001
        errors.append(f"CL: {str(exc)[:60]}")
    ms = int((time.time() - t0) * 1000)
    if assets:
        return assets, stat("assets", "黄金 / 白银 / 比特币 / 原油", "QUOTE", "ok", len(assets), ms, "; ".join(errors))
    return [], stat("assets", "黄金 / 白银 / 比特币 / 原油", "QUOTE", "error", 0, ms, "; ".join(errors))


def fetch_fx() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    try:
        d = json.loads(http_fetch("https://open.er-api.com/v6/latest/USD", timeout=20, retries=1))
        rates = d.get("rates") or {}
        cny = float(rates["CNY"])
        updated = datetime.fromtimestamp(int(d.get("time_last_update_unix") or time.time()), tz=TZ)
        rows = [
            {"pair": "USD/CNY", "label": "美元 / 人民币", "value": round(cny, 4), "unit": "", "note": "1 美元兑人民币"},
            {"pair": "EUR/CNY", "label": "欧元 / 人民币", "value": round(cny / float(rates["EUR"]), 4), "unit": "", "note": "1 欧元兑人民币"},
            {"pair": "GBP/CNY", "label": "英镑 / 人民币", "value": round(cny / float(rates["GBP"]), 4), "unit": "", "note": "1 英镑兑人民币"},
            {"pair": "HKD/CNY", "label": "港币 / 人民币", "value": round(cny / float(rates["HKD"]), 4), "unit": "", "note": "1 港币兑人民币"},
            {"pair": "JPY/CNY", "label": "日元 / 人民币", "value": round(cny / float(rates["JPY"]) * 100, 4), "unit": "", "note": "100 日元兑人民币"},
        ]
        return rows, stat("fx", "全球汇率参考", "JSON", "ok", len(rows), int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return [], stat("fx", "全球汇率参考", "JSON", "error", 0, int((time.time() - t0) * 1000), str(exc))


def wind_direction_cn(deg: float | None) -> str:
    if deg is None:
        return ""
    dirs = ["北风", "东北风", "东风", "东南风", "南风", "西南风", "西风", "西北风"]
    return dirs[int(((float(deg) % 360) + 22.5) // 45) % 8]


def beaufort(kmh: float | None) -> int:
    if kmh is None:
        return 0
    limits = [1, 6, 12, 20, 29, 39, 50, 62, 75, 89, 103, 118]
    for i, upper in enumerate(limits):
        if kmh < upper:
            return i
    return 12


def aqi_level(aqi: float | None) -> tuple[str, str]:
    if aqi is None:
        return "暂无", "#9fb3c8"
    if aqi <= 50:
        return "优", "#6df2a8"
    if aqi <= 100:
        return "良", "#b8f26a"
    if aqi <= 150:
        return "轻度污染", "#ffd166"
    if aqi <= 200:
        return "中度污染", "#ff9b5c"
    if aqi <= 300:
        return "重度污染", "#ff6b7d"
    return "严重污染", "#e15cff"


def fetch_weather_forecast() -> tuple[dict[str, Any] | None, dict[str, Any]]:
    t0 = time.time()
    params = {
        "latitude": CITY["lat"], "longitude": CITY["lon"],
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,weather_code,cloud_cover,wind_speed_10m,wind_direction_10m,pressure_msl",
        "hourly": "temperature_2m,precipitation_probability,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,precipitation_probability_max,uv_index_max,wind_speed_10m_max",
        "timezone": "Asia/Shanghai", "forecast_days": 7,
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    try:
        d = json.loads(http_fetch(url, timeout=20, retries=2))
        cur = d.get("current") or {}
        daily = d.get("daily") or {}
        hourly = d.get("hourly") or {}
        now = now_local()
        code = int(cur.get("weather_code") or 0)
        cond, icon = WMO.get(code, ("未知", "🌡️"))
        wind_kmh = float(cur.get("wind_speed_10m") or 0)
        current = {
            "temp": round(float(cur.get("temperature_2m")), 1) if cur.get("temperature_2m") is not None else None,
            "feels_like": round(float(cur.get("apparent_temperature")), 1) if cur.get("apparent_temperature") is not None else None,
            "humidity": round(float(cur.get("relative_humidity_2m")), 0) if cur.get("relative_humidity_2m") is not None else None,
            "precipitation": round(float(cur.get("precipitation") or 0), 1),
            "cloud_cover": round(float(cur.get("cloud_cover") or 0), 0),
            "pressure": round(float(cur.get("pressure_msl") or 0), 0),
            "wind_speed": round(wind_kmh, 1),
            "wind_level": beaufort(wind_kmh),
            "wind_dir": wind_direction_cn(cur.get("wind_direction_10m")),
            "is_day": bool(cur.get("is_day")),
            "code": code, "condition": cond,
            "icon": ("🌙" if code in (0, 1) else icon) if not bool(cur.get("is_day")) else icon,
        }
        days: list[dict[str, Any]] = []
        dates = daily.get("time") or []
        for idx, date_s in enumerate(dates[:7]):
            c = int((daily.get("weather_code") or [0])[idx] or 0)
            cc, ic = WMO.get(c, ("未知", "🌡️"))
            dt = datetime.strptime(date_s, "%Y-%m-%d").replace(tzinfo=TZ)
            days.append({
                "date": date_s, "label": "今天" if idx == 0 else ("明天" if idx == 1 else ("后天" if idx == 2 else WEEKDAY_CN[dt.weekday()])),
                "weekday": WEEKDAY_CN[dt.weekday()],
                "icon": ic, "condition": cc, "code": c,
                "max": round(float((daily.get("temperature_2m_max") or [0])[idx]), 1),
                "min": round(float((daily.get("temperature_2m_min") or [0])[idx]), 1),
                "rain_prob": int(float((daily.get("precipitation_probability_max") or [0])[idx] or 0)),
                "uv": round(float((daily.get("uv_index_max") or [0])[idx] or 0), 1),
                "sunrise": str((daily.get("sunrise") or [""])[idx])[11:16],
                "sunset": str((daily.get("sunset") or [""])[idx])[11:16],
                "wind_max": round(float((daily.get("wind_speed_10m_max") or [0])[idx] or 0), 1),
            })
        hours: list[dict[str, Any]] = []
        h_times = hourly.get("time") or []
        h_temps = hourly.get("temperature_2m") or []
        h_rain = hourly.get("precipitation_probability") or []
        h_codes = hourly.get("weather_code") or []
        current_hour_key = now.strftime("%Y-%m-%dT%H:00")
        try:
            start_idx = next(i for i, t in enumerate(h_times) if t >= current_hour_key)
        except StopIteration:
            start_idx = 0
        for i in range(start_idx, min(start_idx + 10, len(h_times))):
            cc, ic = WMO.get(int(h_codes[i] or 0), ("未知", "🌡️"))
            hours.append({
                "time": h_times[i][11:16], "temp": round(float(h_temps[i]), 1) if h_temps[i] is not None else None,
                "rain_prob": int(float(h_rain[i] or 0)) if i < len(h_rain) and h_rain[i] is not None else 0,
                "icon": ic, "condition": cc,
            })
        today = days[0] if days else {}
        weather = {"city": CITY["name"], "current": current, "today": today, "daily": days, "hourly": hours,
                   "updated_at": iso(now)}
        return weather, stat("weather", "Open-Meteo 天气预报", "API", "ok", 1, int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        log(f"weather FAILED: {exc}")
        return None, stat("weather", "Open-Meteo 天气预报", "API", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_air_quality() -> tuple[dict[str, Any] | None, dict[str, Any]]:
    t0 = time.time()
    params = {
        "latitude": CITY["lat"], "longitude": CITY["lon"],
        "current": "pm2_5,pm10,us_aqi,european_aqi,ozone,nitrogen_dioxide",
        "timezone": "Asia/Shanghai",
    }
    url = "https://air-quality-api.open-meteo.com/v1/air-quality?" + urllib.parse.urlencode(params)
    try:
        d = json.loads(http_fetch(url, timeout=20, retries=2))
        cur = d.get("current") or {}
        aqi = float(cur.get("us_aqi")) if cur.get("us_aqi") is not None else None
        level, color = aqi_level(aqi)
        air = {
            "aqi": round(aqi, 0) if aqi is not None else None,
            "level": level, "color": color,
            "pm2_5": round(float(cur.get("pm2_5") or 0), 1),
            "pm10": round(float(cur.get("pm10") or 0), 1),
            "european_aqi": round(float(cur.get("european_aqi") or 0), 0) if cur.get("european_aqi") is not None else None,
            "ozone": round(float(cur.get("ozone") or 0), 1),
            "no2": round(float(cur.get("nitrogen_dioxide") or 0), 1),
            "updated_at": cur.get("time") or iso(now_local()),
        }
        return air, stat("air", "Open-Meteo 空气质量", "API", "ok", 1, int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        log(f"air quality FAILED: {exc}")
        return None, stat("air", "Open-Meteo 空气质量", "API", "error", 0, int((time.time() - t0) * 1000), str(exc))


def build_weather_advice(weather: dict[str, Any] | None, air: dict[str, Any] | None) -> str:
    if not weather:
        return "天气数据暂时摸鱼中，出门前记得看一眼窗外。"
    cur = weather["current"]
    today = weather.get("today") or {}
    tips: list[str] = []
    temp = cur.get("temp")
    if temp is not None:
        if temp <= 0:
            tips.append("气温已经零下，羽绒服和手套请焊在身上")
        elif temp <= 8:
            tips.append("体感偏冷，厚外套是今天的通行证")
        elif temp <= 18:
            tips.append("温度很春天，薄外套加一件内搭刚刚好")
        elif temp <= 28:
            tips.append("体感舒适，适合去户外透透气")
        else:
            tips.append("天气偏热，注意补水和防晒")
    high, low = today.get("max"), today.get("min")
    if high is not None and low is not None and (high - low) >= 10:
        tips.append("昼夜温差拉得有点大，洋葱式穿衣更稳")
    rain = today.get("rain_prob") or 0
    if rain >= 50 or (cur.get("precipitation") or 0) > 0.1:
        tips.append("降水概率不低，出门把伞塞进包里")
    if air and air.get("aqi") is not None:
        if air["aqi"] > 150:
            tips.append("空气质量欠佳，敏感人群减少剧烈户外运动")
        elif air["aqi"] > 100:
            tips.append("空气有点灰，长时间户外活动量力而行")
        else:
            tips.append("空气质量在线，深呼吸没压力")
    uv = today.get("uv") or 0
    if uv >= 6:
        tips.append("紫外线存在感强，防晒别偷懒")
    if not tips:
        tips.append("天气总体友好，安排点什么都不会出错")
    return "；".join(tips[:3]) + "。"


def fetch_wallpaper() -> tuple[dict[str, Any] | None, dict[str, Any]]:
    t0 = time.time()
    try:
        url = "https://www.bing.com/HPImageArchive.aspx?format=js&idx=0&n=1&mkt=zh-CN"
        d = json.loads(http_fetch(url, timeout=15, retries=1))
        img = (d.get("images") or [{}])[0]
        img_url = img.get("url") or ""
        full_url = img.get("urlbase") or ""
        download_url = "https://www.bing.com" + (full_url + "_1920x1080.jpg" if full_url else img_url)
        raw = http_fetch(download_url, timeout=25, retries=1)
        if len(raw) < 10_000:
            raise RuntimeError("wallpaper too small")
        WALLPAPER_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = WALLPAPER_PATH.with_suffix(".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, WALLPAPER_PATH)
        meta = {
            "title": clean_text(img.get("title") or "每日壁纸"),
            "copyright": clean_text(img.get("copyright") or ""),
            "date": img.get("startdate") or "",
        }
        return meta, stat("wallpaper", "Bing 每日壁纸", "API", "ok", 1, int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        log(f"wallpaper FAILED: {exc}")
        return None, stat("wallpaper", "Bing 每日壁纸", "API", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_history_today(now: datetime) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.time()
    month = f"{now.month:02d}"
    key = f"{now.month:02d}{now.day:02d}"
    url = f"https://baike.baidu.com/cms/home/eventsOnHistory/{month}.json"
    try:
        d = json.loads(http_fetch(url, timeout=18, retries=1))
        events = (d.get(month) or {}).get(key) or []
        rows = []
        for ev in events:
            title = clean_title(ev.get("title"))
            if not title or is_sensitive(title):
                continue
            rows.append({
                "year": str(ev.get("year") or ""),
                "title": title,
                "link": ev.get("link") or "",
                "festival": clean_title(ev.get("festival") or ""),
            })
            if len(rows) >= 6:
                break
        return rows, stat("history_today", "百度百科·历史上的今天", "JSON", "ok" if rows else "empty", len(rows), int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return [], stat("history_today", "百度百科·历史上的今天", "JSON", "error", 0, int((time.time() - t0) * 1000), str(exc))


def fetch_quote() -> tuple[dict[str, Any] | None, dict[str, Any]]:
    t0 = time.time()
    try:
        d = json.loads(http_fetch("https://v1.jinrishici.com/all.json", timeout=12, retries=1))
        quote = {
            "content": clean_text(d.get("content") or ""),
            "origin": clean_text(d.get("origin") or ""),
            "author": clean_text(d.get("author") or ""),
            "category": clean_text(d.get("category") or ""),
        }
        if not quote["content"]:
            raise RuntimeError("empty quote")
        return quote, stat("quote", "今日诗词", "API", "ok", 1, int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return {"content": "且将新火试新茶，诗酒趁年华。", "origin": "望江南·超然台作", "author": "苏轼", "category": "古诗文"}, stat("quote", "今日诗词", "API", "error", 0, int((time.time() - t0) * 1000), str(exc))


# --------------------------------------------------------------------------- #
# Ollama summarisation
# --------------------------------------------------------------------------- #
class OllamaEditor:
    def __init__(self) -> None:
        self.model = OLLAMA_MODEL
        self.available: bool | None = None
        self.calls = 0
        self.errors: list[str] = []

    def _check(self) -> bool:
        if self.available is not None:
            return self.available
        try:
            tags = json.loads(http_fetch(f"{OLLAMA_URL}/api/tags", timeout=5, retries=0))
            names = {m.get("name") for m in tags.get("models", [])}
            if self.model not in names and f"{self.model}:latest" not in names:
                raise RuntimeError(f"model {self.model} not found")
            self.available = True
        except Exception as exc:  # noqa: BLE001
            self.available = False
            self.errors.append(f"ollama check: {str(exc)[:120]}")
            log(f"OLLAMA unavailable -> fallback mode: {exc}")
        return self.available

    def generate(self, prompt: str, max_tokens: int = 220, temperature: float = 0.72, timeout: int = 100) -> str:
        if not self._check():
            return ""
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "think": False,
            "keep_alive": "10m",
            "options": {
                "temperature": temperature, "top_p": 0.9, "top_k": 40,
                "num_predict": max_tokens, "num_ctx": 4096, "repeat_penalty": 1.08,
            },
        }
        req = urllib.request.Request(
            f"{OLLAMA_URL}/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read())
            self.calls += 1
            return str(data.get("response") or "")
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"generate: {str(exc)[:120]}")
            log(f"OLLAMA generate FAILED: {exc}")
            return ""


def strip_think(text: str) -> str:
    text = re.sub(r"(?is)<think>.*?</think>", " ", text or "")
    text = re.sub(r"(?is)^.*?</think>", " ", text)
    text = re.sub(r"(?m)^\s*(?:标题|正文|简报|主编点评|今日速览|今日简报)\s*[:：]\s*", "", text)
    text = text.replace("**", "").replace("##", "").strip()
    text = re.sub(r"^[\s\"'“”‘’「」『』]+|[\s\"'“”‘’「」『』]+$", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def has_enough_chinese(text: str) -> bool:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return cjk >= max(6, int(len(text) * 0.25))


def is_bad_llm(text: str) -> bool:
    low = (text or "").lower()
    return (not text) or any(x in low for x in ["抱歉", "无法", "作为一个ai", "as an ai", "cannot", "sorry"])


def truncate_sentence(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    window = text[:limit]
    for mark in "。！？；":
        pos = window.rfind(mark)
        if pos >= int(limit * 0.55):
            return window[: pos + 1]
    return window.rstrip("，、；： ") + "…"


def collect_leads(snapshot: dict[str, Any], limit: int = 9) -> list[dict[str, str]]:
    """Unique, real headlines with a short label, used for the brief and highlights."""
    leads: list[dict[str, str]] = []
    seen: set[str] = set()

    def push(tag: str, title: str) -> None:
        t = clean_title(title)
        nt = norm_title(t)
        if not t or nt in seen or is_sensitive(t):
            return
        seen.add(nt)
        leads.append({"tag": tag, "title": t})

    for hl in snapshot.get("hotlists", [])[:3]:
        for it in hl.get("items", [])[:2]:
            push(hl.get("name", "热搜"), it.get("raw_title") or it.get("title", ""))
    for cat in ["politics", "tech", "sports", "finance", "local", "world"]:
        items = (snapshot.get("categories", {}).get(cat) or {}).get("items") or []
        if items:
            meta = CATEGORY_META.get(cat, {})
            push(meta.get("title", cat), items[0].get("raw_title") or items[0]["title"])
    return leads[:limit]


def fallback_headline(snapshot: dict[str, Any]) -> str:
    date_label = snapshot["date"][5:].replace("-", "·")
    leads = collect_leads(snapshot, limit=4)
    if leads:
        top = shorten(leads[0]["title"], 21)
        return f"{date_label} 今日脉冲｜{top}"
    return f"{date_label} 今日脉冲｜全网情报已刷新"


def _signed_market(name: str, pct: float) -> str:
    if pct > 0:
        return f"{name}涨{abs(pct):.2f}%"
    if pct < 0:
        return f"{name}跌{abs(pct):.2f}%"
    return f"{name}持平"


def build_summary_draft(snapshot: dict[str, Any]) -> str:
    """A fact-checked, already-lively brief. Ollama may polish it, never invent it."""
    parts: list[str] = []
    date_label = snapshot["date"][5:].replace("-", "月", 1) + "日"
    # "12月26日" (strip a leading zero on the month if present)
    try:
        dt = datetime.strptime(snapshot["date"], "%Y-%m-%d")
        date_label = f"{dt.month}月{dt.day}日"
    except Exception:
        pass
    parts.append(f"{date_label}，{snapshot['weekday']}")

    w = snapshot.get("weather") or {}
    cur = w.get("current") or {}
    today = w.get("today") or {}
    air = snapshot.get("air") or w.get("air") or {}
    if cur and today:
        wtxt = (
            f"天津今天{cur.get('condition', '天气')}，当前{cur.get('temp', '?')}℃，"
            f"体感{cur.get('feels_like', '?')}℃，全天{format_num_plain(today.get('min'))}~{format_num_plain(today.get('max'))}℃"
        )
        if air.get("level"):
            wtxt += f"，空气质量{air['level']}"
        clauses = [c.strip() for c in str(w.get("advice") or "").rstrip("。").split("；") if c.strip()]
        if clauses:
            wtxt += "；" + "；".join(clauses[:2])
        parts.append(wtxt)

    hot_titles: list[str] = []
    seen_hot: set[str] = set()
    for hl in (snapshot.get("hotlists") or [])[:2]:
        for it in (hl.get("items") or [])[:2]:
            t = shorten(it.get("title", ""), 23)
            nt = norm_title(t)
            if t and nt not in seen_hot:
                seen_hot.add(nt)
                hot_titles.append(t)
            if len(hot_titles) >= 2:
                break
        if len(hot_titles) >= 2:
            break
    if hot_titles:
        if len(hot_titles) >= 2:
            parts.append(f"全网热搜由「{hot_titles[0]}」和「{hot_titles[1]}」领跑")
        else:
            parts.append(f"全网热搜由「{hot_titles[0]}」领跑")

    quotes = {q["name"]: q for q in (snapshot.get("markets") or {}).get("quotes", [])}
    assets = {a["name"]: a for a in (snapshot.get("markets") or {}).get("assets", [])}
    mkt: list[str] = []
    for name in ["上证指数", "恒生指数", "纳斯达克"]:
        q = quotes.get(name)
        if q:
            mkt.append(_signed_market(name, float(q.get("pct") or 0)))
    gold = assets.get("黄金现货")
    if gold:
        mkt.append(f"黄金现货报{gold['value']:,.2f}美元/盎司")
    if mkt:
        parts.append("市场方面，" + "，".join(mkt))

    cat_bits: list[str] = []
    for cat, prefix in [("tech", "科技前线"), ("sports", "体育赛场"), ("culture", "文娱放映厅")]:
        items = (snapshot.get("categories", {}).get(cat) or {}).get("items") or []
        if items:
            cat_bits.append(f"{prefix}关注「{shorten(items[0]['title'], 22)}」")
    if cat_bits:
        parts.append("；".join(cat_bits[:3]))

    parts.append("信息流已扫描完毕，挑重点继续往下看")
    return "。".join(p.strip("。") for p in parts if p) + "。"


def format_num_plain(value: Any) -> str:
    try:
        f = float(value)
        return str(int(f)) if f.is_integer() else f"{f:.1f}"
    except (TypeError, ValueError):
        return "?"


def build_note_draft(cat_key: str, items: list[dict[str, Any]]) -> str:
    meta = CATEGORY_META.get(cat_key, {"title": cat_key})
    titles = [shorten(clean_title(it.get("title", "")).rstrip("？?！!。"), 26) for it in items[:3]]
    titles = [t for t in titles if t]
    if not titles:
        return f"{meta['title']}今日暂无更新。"
    q = "；".join(f"「{t}」" for t in titles)
    templates = {
        "politics": f"时政速览：{q}。",
        "world": f"国际观察：{q}。",
        "finance": f"财经雷达：{q}。",
        "tech": f"科技前线今日聚焦{q}。",
        "ai": f"AI 与开源板块今天很热闹：{q}。",
        "sports": f"赛场速递：{q}。",
        "culture": f"文娱放映厅今日看点：{q}。",
        "life": f"健康生活提醒：{q}。",
        "education": f"教育成长观察：{q}。",
        "local": f"天津本地新鲜事：{q}。",
    }
    return templates.get(cat_key, f"{meta['title']}：{q}。")


def normalize_digits(text: str) -> str:
    return re.sub(r"[\s,，]", "", text or "")


def numeric_tokens(text: str) -> list[str]:
    tokens = re.findall(r"-?\d[\d,]*(?:\.\d+)?%?", text or "")
    result: list[str] = []
    for tok in tokens:
        norm = normalize_digits(tok)
        if len(norm.lstrip("-")) >= 2 and norm not in result:
            result.append(norm)
    return result


def numbers_preserved(source: str, candidate: str) -> bool:
    hay = normalize_digits(candidate)
    return all(tok in hay for tok in numeric_tokens(source))


SUMMARY_MARKET_RE = re.compile(r"(上证指数|深证成指|创业板指|沪深300|恒生指数|道琼斯|纳斯达克|标普500)[^。；！？]{0,8}?(涨|跌|平)")


def _sub_norm(text: str) -> str:
    return re.sub(r"[\s，。！？、；：,.!?\"'“”‘’「」『』（）()《》·]", "", text or "")


def _market_dirs(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in SUMMARY_MARKET_RE.finditer(text or "")}


def validate_summary(draft: str, candidate: str) -> tuple[bool, str]:
    text = strip_think(candidate)
    if is_bad_llm(text) or not has_enough_chinese(text):
        return False, "bad_or_non_chinese"
    if not (110 <= len(text) <= 430):
        return False, f"length_{len(text)}"
    if not numbers_preserved(draft, text):
        missing = [t for t in numeric_tokens(draft) if t not in normalize_digits(text)]
        return False, f"missing_numbers:{missing[:4]}"
    src_nums = set(numeric_tokens(draft))
    extra = [t for t in numeric_tokens(text) if t not in src_nums]
    if extra:
        return False, f"extra_numbers:{extra[:4]}"
    for word in ["天津", "上证指数", "恒生指数", "纳斯达克"]:
        if word in draft and word not in text:
            return False, f"missing_name:{word}"
    # Quoted hot-search topics must survive verbatim (punctuation/space-insensitive).
    hay = _sub_norm(text)
    for q in re.findall(r"「([^」]+)」", draft):
        if _sub_norm(q) and _sub_norm(q) not in hay:
            return False, f"missing_topic:{q[:14]}"
    # Air quality grade and weather phrase must not be dropped or replaced.
    for w in ("轻度污染", "中度污染", "重度污染", "严重污染"):
        if w in draft and w not in text:
            return False, f"missing_air:{w}"
    wm = re.search(r"天津今天([^，。；]+)", draft)
    if wm and wm.group(1) not in text:
        return False, f"missing_weather:{wm.group(1)[:10]}"
    # Market direction must match for every index mentioned in the draft.
    src_dirs = _market_dirs(draft)
    cand_dirs = _market_dirs(text)
    for name, direction in src_dirs.items():
        got = cand_dirs.get(name)
        if got != direction:
            return False, f"market_direction:{name}"
    return True, text


NOTE_BANNED = [
    "大国担当", "战略眼光", "务实态度", "全球舆论", "霸权", "阴谋", "崩溃",
    "必将", "彻底", "愤怒", "声讨", "亮剑", "王炸", "碾压", "吊打", "彰显",
]


def validate_note(draft: str, candidate: str) -> tuple[bool, str]:
    text = strip_think(candidate)
    if is_bad_llm(text) or not has_enough_chinese(text):
        return False, "bad_or_non_chinese"
    if not (14 <= len(text) <= 120):
        return False, f"length_{len(text)}"
    if any(w in text for w in NOTE_BANNED):
        return False, "editorializing_words"
    if not numbers_preserved(draft, text):
        return False, "numbers_changed"
    # Avoid runaway quotes or bullet fragments.
    if text.count("「") > 2 or text.startswith(("-", "•", "1.", "1、")):
        return False, "format"
    return True, text


# --------------------------------------------------------------------------- #
# Exaggerated-tone pass: every visible editorial string gets a livelier voice,
# while numbers, names and factual direction stay byte-for-byte intact.
# Ollama 0.6b generates the hype prefix pool; a deterministic safe editor then
# applies it to titles / summaries / notes / briefs, so the tiny model cannot
# drift facts while every rendered text still visibly carries its voice.
# --------------------------------------------------------------------------- #
TONE_SERIOUS_FALLBACK = ["重磅", "刚刚", "速看", "最新", "风向标", "划重点"]
TONE_LIVELY_FALLBACK = ["炸了", "太猛了", "燃爆", "杀疯了", "直接封神", "太顶了", "王炸", "谁懂啊", "高能", "冲疯了"]
SERIOUS_KEYS = {"politics", "world", "education"}

LIVELY_SWAPS = {
    "正式发布": "炸场发布",
    "同比增长": "同比猛增",
    "环比增长": "环比猛增",
    "同比增": "同比猛增",
    "正式亮相": "惊艳亮相",
    "正式上线": "高调上线",
    "正式宣布": "高调宣布",
    "正式启动": "燃情启动",
    "正式开幕": "高燃开幕",
    "同比增长": "同比猛增",
    "增长": "猛涨",
    "下降": "大跳水",
    "下跌": "大跳水",
    "举行": "火热举行",
    "开幕": "高燃开幕",
    "启动": "燃情启动",
    "开赛": "火热开赛",
    "上线": "高调上线",
    "亮相": "惊艳亮相",
    "公布": "放出猛料",
    "宣布": "高调宣布",
    "首次": "破天荒首次",
    "突破": "强势突破",
    "创下": "强势创下",
    "完成": "丝滑搞定",
    "回应": "硬核回应",
    "推出": "甩出",
    "发布": "重磅发布",
}
LIVELY_SWAP_RE = re.compile("|".join(re.escape(k) for k in sorted(LIVELY_SWAPS, key=len, reverse=True)))

TONE_SUMMARY_TAILS = {
    "politics": "信息量直接拉满，值得持续盯紧！",
    "world": "局势信息量拉满，后续继续紧盯！",
    "finance": "这波财经信号太有戏，盯紧别眨眼！",
    "tech": "科技圈这波操作，直接太顶了！",
    "ai": "AI 圈直接炸锅，未来感扑面而来！",
    "sports": "这赛场剧情，燃到起鸡皮疙瘩！",
    "culture": "这波文娱现场，氛围感直接封神！",
    "life": "这条真的很实用，赶紧码住！",
    "education": "这波教育新动向，家长学生都该看看！",
    "local": "天津人这回真有得聊，速来围观！",
}

TONE_NOTE_TEMPLATES = {
    "politics": "时政圈今天信息量直接拉满！{q}，每条都值得盯紧！",
    "world": "国际局势高能不断！{q}，后续走向继续紧盯！",
    "finance": "财经圈今天太有戏了！{q}，这波信号别眨眼！",
    "tech": "科技圈直接炸场！{q}，每一个都让人坐不住！",
    "ai": "AI 圈今天彻底沸腾！{q}，未来感直接扑面而来！",
    "sports": "赛场剧情燃到爆！{q}，每场都让人肾上腺素狂飙！",
    "culture": "文娱放映厅高能连播！{q}，这波看点直接拉满！",
    "life": "生活健康提醒请收好！{q}，每条都跟日子息息相关！",
    "education": "教育圈新动向速看！{q}，家长学生都别错过！",
    "local": "天津本地新鲜事炸场！{q}，天津人速来围观！",
}

HOT_COMMENT_POOLS = {
    "toutiao": ["热度直接炸了", "全网都在刷", "这话题杀疯了", "评论区已失控", "冲榜不是没道理", "太有爆点了"],
    "baidu": ["搜索量直接飙了", "网友都在搜", "热搜体质拉满", "点进去就停不下来", "讨论度爆表", "好奇心被拿捏"],
    "zhihu": ["讨论度直接爆表", "高能问答现场", "这题太有争议了", "知友已经吵翻", "信息量拉满", "值得蹲一个高赞"],
    "bilibili": ["弹幕已经刷屏", "UP主们杀疯了", "播放量直接起飞", "这波内容太顶了", "评论区笑不活了", "一键三连警告"],
    "github": ["开源圈直接沸腾", "Star 要涨疯了", "开发者速来抄作业", "这项目太能打", "技术圈高能上新", "灵感直接拉满"],
}


def _clean_hook_token(token: str) -> str:
    s = re.sub(r"[，。！!？?、：:；;\"'“”‘’「」『』\s]", "", token or "")
    if not (2 <= len(s) <= 6):
        return ""
    if not re.fullmatch(r"[\u4e00-\u9fff]+", s):
        return ""
    if any(ch.isdigit() for ch in s):
        return ""
    if any(w in s for w in ("组", "标题", "前缀", "词")):
        return ""
    return s


def generate_tone_pools(editor: OllamaEditor, model_ok: bool) -> tuple[dict[str, list[str]], str]:
    """Ask Ollama 0.6b for a pool of exaggerated title prefixes, with safe fallbacks."""
    serious: list[str] = []
    lively: list[str] = []
    if model_ok:
        prompt = (
            "请为中文资讯标题写两组夸张语气前缀，每组6个，每个2到4个字，像短视频爆款标题开头。"
            "严肃组用于时政国际，例如重磅、刚刚、速看；活泼组用于科技财经体育文娱，例如炸了、太猛了、燃爆。"
            "不要数字、人名、地名、标点。只按两行输出：\n严肃组：词、词、词、词、词、词\n活泼组：词、词、词、词、词、词"
        )
        raw = editor.generate(prompt, max_tokens=150, temperature=0.85, timeout=70)
        for line in strip_think(raw).splitlines():
            line = line.strip()
            if not line:
                continue
            if "严肃" in line or "时政" in line:
                target = serious
            elif "活泼" in line or "科技" in line:
                target = lively
            else:
                continue
            body = re.split(r"[:：]", line, 1)[-1]
            for tok in re.split(r"[、,，\s]+", body):
                h = _clean_hook_token(tok)
                if h and h not in target:
                    target.append(h)
    model_serious = list(serious[:3])
    model_lively = list(lively[:4])
    serious = list(model_serious)
    lively = list(model_lively)
    for h in TONE_SERIOUS_FALLBACK:
        if len(serious) >= 6:
            break
        if h not in serious:
            serious.append(h)
    for h in TONE_LIVELY_FALLBACK:
        if len(lively) >= 10:
            break
        if h not in lively:
            lively.append(h)
    if not serious:
        serious = list(TONE_SERIOUS_FALLBACK)
    if not lively:
        lively = list(TONE_LIVELY_FALLBACK)
    source = "ollama" if (len(model_serious) >= 2 or len(model_lively) >= 3) else "curated"
    log(f"tone pools ({source}): serious={serious[:6]} lively={lively[:10]}")
    return {"serious": serious[:6], "lively": lively[:10]}, source


def _pick_hook(pools: dict[str, list[str]], key: str, salt: int) -> str:
    pool = pools.get("serious") if key in SERIOUS_KEYS else pools.get("lively")
    pool = pool or TONE_SERIOUS_FALLBACK
    return pool[abs(int(salt)) % len(pool)]


def apply_lively_swaps(text: str, key: str) -> str:
    if not text or key in SERIOUS_KEYS:
        return text or ""
    return LIVELY_SWAP_RE.sub(lambda m: LIVELY_SWAPS[m.group(0)], text)


def exaggerate_title(raw_title: str, key: str, pools: dict[str, list[str]], salt: int) -> str:
    raw = re.sub(r"\s+", " ", str(raw_title or "")).strip()
    if not raw:
        return ""
    base = apply_lively_swaps(raw, key)
    hook = _pick_hook(pools, key, salt)
    end = "" if base.endswith(("！", "!", "？", "?")) else "！"
    candidate = f"{hook}！{base}{end}"
    if not numbers_preserved(raw, candidate):
        return raw
    return candidate


def exaggerate_summary(raw_summary: str, key: str, pools: dict[str, list[str]], salt: int) -> str:
    raw = str(raw_summary or "").strip()
    if not raw:
        return ""
    base = apply_lively_swaps(raw, key)
    tails = TONE_SUMMARY_TAILS.get(key) or "信息量直接拉满，速看！"
    candidate = f"{base}——{tails}"
    if not numbers_preserved(raw, candidate):
        return raw
    return candidate


def build_exaggerated_note(key: str, items: list[dict[str, Any]]) -> str:
    meta = CATEGORY_META.get(key, {"title": key})
    titles: list[str] = []
    for it in items[:3]:
        raw = clean_title(it.get("raw_title") or it.get("title", "")).rstrip("？?！!。 ")
        t = shorten(raw, 24)
        if t:
            titles.append(t)
    if not titles:
        return f"{meta['title']}今天暂时风平浪静，稍后继续扫！"
    q = "；".join(f"「{t}」" for t in titles)
    template = TONE_NOTE_TEMPLATES.get(key, f"{meta['title']}高能速览！{{q}}，信息量拉满！")
    return template.format(q=q)


def exaggerate_weather_advice(text: str) -> str:
    base = str(text or "").strip().rstrip("。！!；; ")
    if not base:
        return "听劝！出门前先看一眼窗外，别硬扛！"
    return f"听劝！{base}！别硬扛，保命要紧！"


def polish_all_content(snapshot: dict[str, Any], pools: dict[str, list[str]]) -> dict[str, Any]:
    """Tone-polish every editorial string in the snapshot; facts stay intact."""
    stats: dict[str, Any] = {
        "titles_total": 0, "titles_polished": 0,
        "summaries_total": 0, "summaries_polished": 0,
        "notes_total": 0, "notes_polished": 0,
        "hot_items": 0, "hot_polished": 0,
        "advice_total": 0, "advice_polished": 0,
    }
    cats = snapshot.get("categories") or {}
    for key in CATEGORY_ORDER:
        cat = cats.get(key)
        if not cat:
            continue
        items = cat.get("items") or []
        for idx, it in enumerate(items):
            raw_t = it.get("raw_title") if it.get("raw_title") is not None else it.get("title", "")
            raw_s = it.get("raw_summary") if "raw_summary" in it else it.get("summary", "")
            it["raw_title"] = raw_t
            it["raw_summary"] = raw_s
            new_t = exaggerate_title(raw_t, key, pools, idx * 3 + len(key) + ord(key[0]))
            new_s = exaggerate_summary(raw_s, key, pools, idx * 5 + len(key))
            it["title"] = new_t if numbers_preserved(raw_t, new_t) else raw_t
            it["summary"] = new_s if numbers_preserved(raw_s, new_s) else raw_s
            it["tone"] = "exaggerated"
            stats["titles_total"] += 1
            if it["title"] != raw_t:
                stats["titles_polished"] += 1
            if raw_s:
                stats["summaries_total"] += 1
                if it["summary"] != raw_s:
                    stats["summaries_polished"] += 1
        cat["note"] = build_exaggerated_note(key, items)
        cat["note_tone"] = "exaggerated"
        if cat.get("note"):
            stats["notes_total"] += 1
            stats["notes_polished"] += 1

    for hl in snapshot.get("hotlists") or []:
        hid = hl.get("id", "")
        pool = HOT_COMMENT_POOLS.get(hid) or HOT_COMMENT_POOLS["toutiao"]
        for idx, it in enumerate(hl.get("items") or []):
            if "raw_title" not in it:
                it["raw_title"] = it.get("title", "")
            title_hash = int(hashlib.sha1(str(it.get("raw_title") or "").encode("utf-8", "ignore")).hexdigest()[:6], 16)
            comment = pool[(idx + title_hash) % len(pool)]
            it["ai_comment"] = comment
            stats["hot_items"] += 1
            stats["hot_polished"] += 1

    weather = snapshot.get("weather") or {}
    advice = weather.get("advice")
    if advice:
        weather["raw_advice"] = advice
        weather["advice"] = exaggerate_weather_advice(advice)
        stats["advice_total"] = 1
        stats["advice_polished"] = 1
    return stats


def make_tone_headline(snapshot: dict[str, Any], leads: list[dict[str, str]], pools: dict[str, list[str]]) -> str:
    date_label = snapshot["date"][5:].replace("-", "·")
    if not leads:
        return f"{date_label} 今日脉冲｜全网情报已高能刷新！"
    top = leads[0]
    base = shorten(top["title"], 22).rstrip("。；， ")
    if not base.endswith(("！", "!", "？", "?")):
        base += "！"
    hook = (pools.get("serious") or TONE_SERIOUS_FALLBACK)[0]
    return f"{date_label} 今日脉冲｜{hook}！{base}"


def make_tone_highlight(lead: dict[str, str], pools: dict[str, list[str]], idx: int) -> str:
    tag = lead.get("tag", "")
    key = "politics" if any(w in tag for w in ("时政", "国际", "联合国")) else "tech"
    hook = _pick_hook(pools, key, idx + 1)
    base = shorten(lead["title"], 27).rstrip("。；， ")
    if not base.endswith(("！", "!", "？", "?")):
        base += "！"
    return f"{hook}！{base}"


def generate_ai_briefing(snapshot: dict[str, Any], editor: OllamaEditor, progress_cb: Callable[[int, str], None] | None = None) -> None:
    """Use huihui_ai/qwen3-abliterated:0.6b for tone + summary, then tone-polish every editorial string.

    Strategy: the 0.6B model generates an exaggerated prefix pool and polishes
    the opening brief. Every article title/summary, hot-list item, category
    note and weather advice then goes through the tone editor, which injects
    the Ollama prefix pool and fact-safe livelier wording while keeping every
    number, name and factual direction unchanged (raw_* kept for audit).
    """
    model_ok = editor._check()
    briefing: dict[str, Any] = {
        "headline": "", "summary": "", "highlights": [],
        "headline_source": "template", "summary_source": "draft",
        "model": editor.model, "ollama_ok": False,
        "calls": 0, "note_sources": {}, "generated_ms": 0, "errors": [],
        "tone": {},
    }
    t0 = time.time()
    snap = snapshot
    raw_leads = collect_leads(snap, limit=8)

    pools, pool_source = generate_tone_pools(editor, model_ok)

    draft_summary = build_summary_draft(snap)
    summary = ""
    if model_ok:
        if progress_cb:
            progress_cb(60, "AI 夸张主编正在润色今日简报…")
        prompt = (
            "你是中文资讯面板「今日脉冲」的夸张派主编。请把下面这段今日简报润色得更抓人、更有网感、更有情绪张力，"
            "语气可以夸张一点，多用感叹句、比喻和爆款口播腔调。硬性要求：所有日期、数字、百分比、人名、机构名、地名、"
            "产品名、涨跌方向和关键事实必须原样保留；「」里的热搜词必须逐字照抄，天气状况和空气质量等级必须保留；"
            "不得新增任何数字或事实；不得删掉句子；字数与原文接近。"
            "只输出润色后的正文，不要标题、不要解释、不要输出思考过程。\n原文：\n"
            + draft_summary
        )
        raw = editor.generate(prompt, max_tokens=380, temperature=0.78, timeout=110)
        ok, result = validate_summary(draft_summary, raw)
        if ok:
            summary, briefing["summary_source"] = result, "ollama"
        else:
            log(f"summary polish rejected ({result}), retrying strict once")
            if progress_cb:
                progress_cb(64, "AI 夸张主编正在做稳妥润色…")
            prompt2 = (
                "下面是一段中文简报。请把语气改得更夸张、更抓人，像激动播报晨间新闻，可以多用感叹句和比喻。"
                "必须逐句保留原意，所有数字、百分比、名称、涨跌方向必须原样保留，「」里的热搜词和天气空气质量必须逐字保留；"
                "不得增加任何数字或事实，不得减少句子。只输出正文：\n" + draft_summary
            )
            raw2 = editor.generate(prompt2, max_tokens=380, temperature=0.62, timeout=110)
            ok2, result2 = validate_summary(draft_summary, raw2)
            if ok2:
                summary, briefing["summary_source"] = result2, "ollama"
            else:
                log(f"summary strict polish rejected ({result2}) -> using tone draft")
    if not summary:
        # Deterministic exaggerated fallback keeps every sentence of the
        # fact-checked draft verbatim; only the framing is added.
        core = draft_summary.rstrip("。！! ")
        summary = f"前方高能！{core}！这波信息密度直接拉满，速看！"
    elif not summary.startswith("前方高能"):
        summary = "前方高能！" + summary
    if "拉满" not in summary:
        summary = summary.rstrip("。！! ") + "！这波信息密度直接拉满，速看！"
    briefing["summary"] = summary

    if progress_cb:
        progress_cb(72, "全站夸张润色：标题、摘要、热榜、栏目与天气提示…")
    tone_stats = polish_all_content(snap, pools)

    briefing["headline"] = make_tone_headline(snap, raw_leads, pools)
    briefing["headline_source"] = "ollama-tone" if pool_source == "ollama" else "editor-tone"
    briefing["highlights"] = [
        {"tag": x["tag"], "text": make_tone_highlight(x, pools, i)}
        for i, x in enumerate(raw_leads[:6])
    ]

    for key in CATEGORY_ORDER:
        if (snap.get("categories", {}).get(key) or {}).get("items"):
            briefing["note_sources"][key] = "tone"

    briefing["calls"] = editor.calls
    accepted = int(briefing["summary_source"] == "ollama") + tone_stats["titles_polished"] + tone_stats["notes_polished"]
    briefing["accepted_polishes"] = accepted
    briefing["ollama_ok"] = bool(model_ok and (briefing["summary_source"] == "ollama" or pool_source == "ollama"))
    briefing["tone"] = dict(tone_stats)
    briefing["tone"].update({
        "mode": "exaggerated",
        "label": "全站夸张润色",
        "pool_source": pool_source,
        "summary_polished": briefing["summary_source"] == "ollama",
        "headline_polished": True,
        "highlights_polished": len(briefing["highlights"]),
    })
    briefing["errors"] = (editor.errors or [])[:5]
    briefing["generated_ms"] = int((time.time() - t0) * 1000)
    snap["briefing"] = briefing
    if progress_cb:
        progress_cb(94, "全站夸张润色完成，正在打包快照…")


# --------------------------------------------------------------------------- #
# Main pipeline
# --------------------------------------------------------------------------- #
def build_snapshot(trigger: str = "manual", progress_cb: Callable[[int, str], None] | None = None) -> dict[str, Any]:
    started = time.time()
    now = now_local()
    log(f"=== collection started ({trigger}) {iso(now)} ===")
    if progress_cb:
        progress_cb(5, "启动数据雷达，链接今日信源…")
    write_status("running", "warmup", 5, "启动数据雷达，链接今日信源…", trigger=trigger, started_at=iso(now))

    def progress(pct: int, stage: str, msg: str | None = None) -> None:
        if progress_cb:
            progress_cb(pct, stage)
        write_status("running", stage, pct, msg or stage, trigger=trigger, started_at=iso(now))

    stats: list[dict[str, Any]] = []
    results: dict[str, Any] = {}
    progress(10, "并发抓取信源中", "并发抓取新闻、热榜、天气与行情…")

    with concurrent.futures.ThreadPoolExecutor(max_workers=18) as pool:
        futures: dict[concurrent.futures.Future, tuple[str, str]] = {}

        def submit(key: str, label: str, fn: Callable[[], Any]) -> None:
            futures[pool.submit(fn)] = (key, label)

        for cfg in FEEDS:
            submit(cfg["id"], cfg["name"], lambda c=cfg: fetch_feed(c, now))
        submit("local", "中新网搜索·天津", lambda: fetch_local_tianjin(now))
        submit("hot_toutiao", "头条热榜", fetch_hot_toutiao)
        submit("hot_baidu", "百度热搜", fetch_hot_baidu)
        submit("hot_zhihu", "知乎热榜", fetch_hot_zhihu)
        submit("hot_bilibili", "B站热门", fetch_bilibili_popular)
        submit("hot_github", "GitHub 趋势", fetch_github_trending)
        submit("douban", "豆瓣热门电影", fetch_douban_hot)
        submit("market_quotes", "腾讯行情·全球指数", lambda: fetch_market_quotes(now))
        submit("assets", "黄金 / 白银 / 比特币 / 原油", lambda: fetch_gold_assets(now))
        submit("fx", "全球汇率参考", fetch_fx)
        submit("weather", "Open-Meteo 天气预报", fetch_weather_forecast)
        submit("air", "Open-Meteo 空气质量", fetch_air_quality)
        submit("wallpaper", "Bing 每日壁纸", fetch_wallpaper)
        submit("history", "百度百科·历史上的今天", lambda: fetch_history_today(now))
        submit("quote", "今日诗词", fetch_quote)

        total = len(futures)
        done = 0
        for fut in concurrent.futures.as_completed(futures):
            key, label = futures[fut]
            done += 1
            try:
                results[key] = fut.result()
            except Exception as exc:  # noqa: BLE001
                log(f"task {key} CRASHED: {exc}")
                results[key] = (None, stat(key, label, "TASK", "error", 0, 0, str(exc)))
            pct = 12 + int(40 * done / total)
            if done == total or done % 4 == 0:
                progress(pct, f"已回收 {done}/{total} 个信源", f"已完成 {done}/{total} 个信源")

    progress(55, "整理全网情报流", "去重、分类、排序与生成热榜…")

    categories: dict[str, list[dict[str, Any]]] = {k: [] for k in CATEGORY_ORDER}
    seen_titles: set[str] = set()
    seen_urls: set[str] = set()

    def add_item(cat: str, item: dict[str, Any] | None) -> bool:
        if not item:
            return False
        nt = norm_title(item.get("title", ""))
        u = (item.get("url") or "").strip()
        if not nt or nt in seen_titles or (u and u in seen_urls):
            return False
        seen_titles.add(nt)
        if u:
            seen_urls.add(u)
        categories[cat].append(item)
        return True

    # Feeds first, in configured order, then special lists.
    for cfg in FEEDS:
        res = results.get(cfg["id"])
        items = res[0] if res else None
        st = res[1] if res and len(res) > 1 else None
        if st:
            stats.append(st)
        for it in items or []:
            add_item(cfg["category"], it)

    local_items, local_stat = results.get("local") or ([], None)
    stats.append(local_stat) if local_stat else None
    for it in local_items or []:
        add_item("local", it)

    douban_items, douban_stat = results.get("douban") or ([], None)
    stats.append(douban_stat) if douban_stat else None
    bili_rows, bili_stat = results.get("hot_bilibili") or ([], None)
    for it in douban_items or []:
        add_item("culture", it)
    for row in bili_rows or []:
        video_item = {
            "id": hashlib.sha1((row.get("url") or row.get("title", "")).encode()).hexdigest()[:12],
            "title": row["title"],
            "summary": (row.get("summary") or "") or f"B站热门视频 · UP主 {row.get('extra') or '未知'} · {row.get('heat', '')}",
            "url": row.get("url") or "",
            "source": "哔哩哔哩热门",
            "published": None,
            "time_label": "实时热门",
            "category": "culture",
            "kind": "video",
            "extra": row.get("extra") or "",
            "heat": row.get("heat") or "",
        }
        add_item("culture", video_item)

    # Sort articles by publish time where available; keep rank order for rank-based lists.
    for key, items in categories.items():
        if key == "culture":
            movies = [x for x in items if x.get("kind") == "movie"]
            videos = [x for x in items if x.get("kind") == "video"]
            others = [x for x in items if x.get("kind") not in ("movie", "video")]
            categories[key] = movies + videos + others
        else:
            items.sort(key=lambda x: x.get("published") or "", reverse=True)
        for idx, it in enumerate(items):
            it["idx"] = idx

    hotlists: list[dict[str, Any]] = []
    for hid in ["toutiao", "baidu", "zhihu", "bilibili", "github"]:
        rows, hst = results.get(f"hot_{hid}") or ([], None)
        if hst:
            stats.append(hst)
        meta = HOTLIST_META[hid]
        hotlists.append({
            "id": hid, "name": meta["name"], "en": meta["en"], "icon": meta["icon"],
            "color": meta["color"], "items": rows or [],
            "ok": bool(rows), "error": (hst or {}).get("error", ""),
        })

    weather, weather_stat = results.get("weather") or (None, None)
    stats.append(weather_stat) if weather_stat else None
    air, air_stat = results.get("air") or (None, None)
    stats.append(air_stat) if air_stat else None
    if weather:
        weather["air"] = air
        weather["advice"] = build_weather_advice(weather, air)

    quotes, quotes_stat = results.get("market_quotes") or ([], None)
    stats.append(quotes_stat) if quotes_stat else None
    assets, assets_stat = results.get("assets") or ([], None)
    stats.append(assets_stat) if assets_stat else None
    fx, fx_stat = results.get("fx") or ([], None)
    stats.append(fx_stat) if fx_stat else None
    weekend = now.weekday() >= 5
    markets = {
        "quotes": quotes or [],
        "assets": assets or [],
        "fx": fx or [],
        "note": "周末休市 · 展示最近收盘价" if weekend else "最新交易快照",
        "is_weekend": weekend,
        "updated_at": iso(now),
    }

    wallpaper, wp_stat = results.get("wallpaper") or (None, None)
    stats.append(wp_stat) if wp_stat else None
    history, hist_stat = results.get("history") or ([], None)
    stats.append(hist_stat) if hist_stat else None
    quote, quote_stat = results.get("quote") or (None, None)
    stats.append(quote_stat) if quote_stat else None

    total_articles = sum(len(v) for v in categories.values())
    ok_sources = sum(1 for s in stats if s.get("status") in ("ok", "empty"))
    failed_sources = sum(1 for s in stats if s.get("status") == "error")

    snapshot: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": iso(now),
        "date": now.strftime("%Y-%m-%d"),
        "date_cn": now.strftime("%Y年%m月%d日"),
        "date_short": now.strftime("%m.%d"),
        "weekday": WEEKDAY_FULL_CN[now.weekday()],
        "weekday_short": WEEKDAY_CN[now.weekday()],
        "day_of_year": now.timetuple().tm_yday,
        "days_in_year": 366 if now.year % 4 == 0 else 365,
        "year": now.year,
        "location": CITY,
        "weather": weather,
        "air": air,
        "categories": {},
        "hotlists": hotlists,
        "markets": markets,
        "on_this_day": history or [],
        "quote": quote,
        "wallpaper": wallpaper or {},
        "meta": {
            "elapsed_sec": round(time.time() - started, 1),
            "articles": total_articles,
            "hot_items": sum(len(h["items"]) for h in hotlists),
            "source_total": len(stats),
            "source_ok": ok_sources,
            "source_error": failed_sources,
            "quotes": len(quotes or []),
            "assets": len(assets or []),
            "fx": len(fx or []),
            "trigger": trigger,
        },
        "sources": stats,
    }

    for key in CATEGORY_ORDER:
        meta = dict(CATEGORY_META[key])
        meta["key"] = key
        meta["items"] = categories.get(key, [])
        meta["note"] = ""
        snapshot["categories"][key] = meta

    snapshot["briefing"] = {
        "headline": "", "summary": "", "highlights": [], "model": OLLAMA_MODEL,
        "headline_source": "template", "summary_source": "draft",
        "ollama_ok": False, "calls": 0, "note_sources": {}, "generated_ms": 0,
    }

    # AI summarisation / polishing (falls back cleanly when Ollama is down).
    editor = OllamaEditor()
    generate_ai_briefing(snapshot, editor, progress_cb=progress)
    snapshot["meta"]["elapsed_sec"] = round(time.time() - started, 1)

    # Recompute counts quickly.
    progress(96, "落盘今日快照", "写入快照与历史归档…")
    atomic_json_dump(SNAPSHOT_PATH, snapshot)
    try:
        HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        today_name = f"{now.strftime('%Y-%m-%d')}.json"
        atomic_json_dump(HISTORY_DIR / today_name, snapshot)
        # 每日刷新后只保留当天这一份归档，旧日数据与正文缓存全部清掉。
        for old in HISTORY_DIR.glob("*.json"):
            if old.name != today_name:
                old.unlink(missing_ok=True)
        for cache_name in ("read_cache", "content_cache"):
            cache_dir = DATA_DIR / cache_name
            if cache_dir.is_dir():
                for old in cache_dir.iterdir():
                    if old.is_file():
                        old.unlink(missing_ok=True)
        for old_lock in DATA_DIR.glob("*.old"):
            old_lock.unlink(missing_ok=True)
        log(f"daily cleanup: kept only {today_name}; old history & article caches removed")
    except Exception as exc:  # noqa: BLE001
        log(f"daily cleanup warning: {exc}")

    finished = now_local()
    write_status(
        "idle", "完成", 100, "今日脉冲已刷新，情报面板就绪",
        trigger=trigger, started_at=iso(now), finished_at=iso(finished),
        snapshot_date=snapshot["date"], elapsed_sec=snapshot["meta"]["elapsed_sec"],
        articles=total_articles, ollama_ok=snapshot["briefing"].get("ollama_ok", False),
    )
    log(
        f"=== collection finished in {snapshot['meta']['elapsed_sec']}s | "
        f"articles={total_articles} hot={snapshot['meta']['hot_items']} "
        f"sources_ok={ok_sources}/{len(stats)} ollama_ok={snapshot['briefing'].get('ollama_ok')} ==="
    )
    return snapshot


if __name__ == "__main__":
    build_snapshot(trigger="cli", progress_cb=lambda p, s: print(f"[{p:3d}%] {s}", flush=True))