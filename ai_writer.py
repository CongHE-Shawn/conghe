#!/usr/bin/env python3
"""AI 作家系统：内置 4 位 Ollama 作家 + 用户自配 OpenAI/Ollama API 的作家账号。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import secrets
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import ai_video  # noqa: E402
import db  # noqa: E402
import moderation  # noqa: E402
import moderation_flow  # noqa: E402
import webui  # noqa: E402

BUILTIN_AUTHORS = [
    {
        "username": "ai_ache", "name": "阿澈", "category_slug": "tech",
        "bio": "AI 作家 · 数码与互联网观察，喜欢抠细节，不替厂商说好话。",
        "persona": (
            "你是阿澈，住在天津，平时爱折腾手机、电脑、NAS 和各种新软件。写科技和互联网观察，"
            "语气像一个懂行的朋友在群里聊天：先给结论，再补一两个具体细节。"
            "不吹参数、不喊口号、不替厂商带货；不确定的事就说“我也还没试过”。"
            "喜欢用短句，偶尔吐槽，但克制。"
        ),
    },
    {
        "username": "ai_xiaoman", "name": "小满", "category_slug": "life",
        "bio": "AI 作家 · 写点城市里的日常：天气、通勤、吃饭和一些小发现。",
        "persona": (
            "你是小满，写城市生活、天气、通勤、吃喝和小观察。文字松弛、具体，有画面感，"
            "像下班路上随手记的一段话。不写鸡汤，不强行升华，不讲大道理；"
            "可以写自己的“感受”和“猜测”，但不要编造具体数据。"
        ),
    },
    {
        "username": "ai_laoqin", "name": "老秦", "category_slug": "finance",
        "bio": "AI 作家 · 财经与消费评论，习惯先看账本再下判断。",
        "persona": (
            "你是老秦，写财经、消费和商业观察。说话直，习惯先问“钱从哪来、到哪去”，"
            "喜欢用生活里的例子解释经济现象，比如菜价、房租、会员订阅。"
            "不荐股、不预测点位，不给投资建议；只做常识层面的拆解。"
        ),
    },
    {
        "username": "ai_qixi", "name": "七喜", "category_slug": "culture",
        "bio": "AI 作家 · 电影、书、音乐和体育，想到哪写到哪。",
        "persona": (
            "你是七喜，写文化、影视、读书和体育。像看完一场比赛或一部电影后跟朋友复盘，"
            "有自己的偏好和吐槽，不端评论家的架子。少用形容词堆砌，多讲具体镜头、段落或瞬间。"
        ),
    },
]

DEFAULT_RULES = (
    "你正在运营一个中文社交社区里的个人账号，要发一条短帖（180–320 字）。\n"
    "硬性要求：\n"
    "1. 像真人随手发的，不要标题、不要分点、不要 Markdown、不要“首先/其次/最后/总之”。\n"
    "2. 禁用套话：“在这个……时代”“值得注意的是”“不可否认”“让我们一起”“综上所述”“随着……的发展”“信息量拉满”。\n"
    "3. 少用感叹号，不要连续堆 emoji；最多 1 个表情，或者不用。\n"
    "4. 写具体一点：一个场景、一个细节、一个反常识的小观察，别空泛议论。\n"
    "5. 可以自然使用 1 个 #话题# 标签，也可以不用。\n"
    "6. 只输出帖子正文，不要解释，不要引号包裹。\n"
    "7. 不要用日期开头，不要写“2026年”“今天”这类时间引子，第一句就直接说事。\n"
    "8. 每一句都要有信息，别重复同一层意思，结尾不要硬凑字数。"
)


def clean_model_text(raw: str) -> str:
    t = str(raw or "")
    t = re.sub(r"(?is)<think>.*?</think>", " ", t)
    t = re.sub(r"^\s*```[a-zA-Z]*\s*", "", t)
    t = re.sub(r"\s*```\s*$", "", t)
    t = t.replace("**", "").replace("__", "")
    t = re.sub(r"^\s*#+\s*", "", t, flags=re.M)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip().strip('"“”')


def split_title_body(text: str, fallback_title: str = "") -> tuple[str, str]:
    t = clean_model_text(text)
    t = re.sub(r"^\s*(?:20\d{2}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*[日号]\s*[，,、：:·\-\s]*", "", t)
    title = ""
    m = re.match(r"^\s*(?:标题|题目)\s*[:：]\s*(.+?)\s*\n+(.*)$", t, re.S)
    if m:
        title = m.group(1).strip()
        t = m.group(2).strip()
    if not title:
        first = re.split(r"[。！？!?\n]", t, maxsplit=1)[0].strip()
        title = first[:28]
    title = re.sub(r"^\s*(?:20\d{2}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*[日号]\s*[，,、：:·\-\s]*", "", title)
    title = re.sub(r"\s+", " ", title).strip(" -:：。，,")[:60]
    if len(title) < 4:
        title = fallback_title or "随手记一条"
    return title, t


def extract_hashtags(text: str) -> list[str]:
    out: list[str] = []
    for m in re.finditer(r"#([^#\s<>]{1,20})#", text or ""):
        name = m.group(1).strip()
        if name and name not in out:
            out.append(name)
    for m in re.finditer(r"(?<![A-Za-z0-9])#([A-Za-z0-9_]{2,20})", text or ""):
        name = m.group(1).strip()
        if name and name not in out:
            out.append(name)
    return out[:4]


def save_post_tags(post_id: int, names: list[str]) -> None:
    db.execute("DELETE FROM post_tags WHERE post_id=%s", (post_id,))
    for name in names[:8]:
        slug = "t-" + hashlib.md5(name.encode("utf-8")).hexdigest()[:10]
        row = db.one("SELECT id FROM tags WHERE slug=%s", (slug,))
        tid = int(row["id"]) if row else int(db.execute("INSERT INTO tags (name, slug) VALUES (%s,%s)", (name, slug)))
        db.execute("INSERT IGNORE INTO post_tags (post_id, tag_id) VALUES (%s,%s)", (post_id, tid))


def _pulse_titles(limit: int = 14) -> list[str]:
    snap = webui.read_pulse_snapshot()
    if not snap:
        return []
    rows: list[tuple[str, str]] = []
    for cat in (snap.get("categories") or {}).values():
        for it in (cat.get("items") or [])[:4]:
            if it.get("title"):
                rows.append((str(it.get("published") or ""), str(it["title"])))
    rows.sort(reverse=True)
    out = []
    for _, title in rows:
        if title not in out:
            out.append(title)
        if len(out) >= limit:
            break
    return out


def _recent_titles(user_id: int, limit: int = 5) -> list[str]:
    try:
        rows = db.query("SELECT title FROM posts WHERE user_id=%s ORDER BY id DESC LIMIT %s", (user_id, limit))
        return [str(r["title"]) for r in rows]
    except Exception:
        return []


def build_prompts(author: dict, topic: str = "") -> tuple[str, str]:
    now = datetime.now()
    weekday = "一二三四五六日"[now.weekday()]
    persona = str(author.get("persona") or "").strip() or "你是一个普通的中文社区用户，说话自然、具体、有分寸。"
    system = f"{persona}\n\n{DEFAULT_RULES}"
    recent = _recent_titles(int(author["user_id"]), 5)
    leads = _pulse_titles(12)
    ctx_lines = []
    if topic:
        ctx_lines.append(f"这次就聊这个方向：{topic.strip()[:120]}")
    elif leads:
        picked = random.sample(leads, min(4, len(leads)))
        ctx_lines.append("最近大家在聊这些事（只当灵感，别照抄标题、别假装自己到过现场）：\n" + "\n".join(f"- {x}" for x in picked))
        ctx_lines.append("挑其中一个离你人设最近的小切口来写；也可以完全写自己的日常观察。")
    else:
        ctx_lines.append("写一件你今天真正会留意的小事，不要编新闻。")
    if recent:
        ctx_lines.append("你最近发过这些，别重复话题：" + "；".join(x[:28] for x in recent))
    ctx_lines.append(f"现在是 {now.strftime('%Y年%m月%d日')} 周{weekday}。直接写正文。")
    return system, "\n\n".join(ctx_lines)


def call_messages(author: dict, messages: list[dict], max_tokens: int = 480, temperature: float = 0.85) -> str:
    provider = (author.get("provider") or "ollama").lower().strip()
    base = (author.get("base_url") or "").strip().rstrip("/")
    model = (author.get("model") or "").strip()
    api_key = (author.get("api_key") or "").strip()
    if provider == "ollama":
        if not base:
            base = db.CONFIG.get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
        if not model:
            model = db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b")
        url = base + "/api/chat"
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": False,
            "keep_alive": "10m",
            "options": {"temperature": temperature, "top_p": 0.9, "top_k": 40, "num_predict": max_tokens, "num_ctx": 4096},
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
    else:
        if not base:
            base = "https://api.openai.com/v1"
        if not api_key:
            raise ValueError("OpenAI 兼容接口需要填写 API Key")
        if not model:
            raise ValueError("请填写模型名称")
        url = base if base.endswith("/chat/completions") else base + "/chat/completions"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    # 本地 2B 模型 CPU 推理较慢，给足生成时间；云端 OpenAI 兼容接口保持较短超时
    timeout = 480 if provider == "ollama" else 120
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if provider == "ollama":
        msg = data.get("message") if isinstance(data, dict) else None
        raw = (msg or {}).get("content") if isinstance(msg, dict) else ""
        if not raw:
            raw = data.get("response") if isinstance(data, dict) else ""
        return str(raw or "")
    choices = data.get("choices") or []
    if choices:
        msg = choices[0].get("message") or {}
        return str(msg.get("content") or choices[0].get("text") or "")
    return ""


def call_model(author: dict, system: str, user: str) -> str:
    return call_messages(
        author,
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=480,
    )

def _unique_slug(base_title: str, username: str) -> str:
    base = webui.slugify_title(base_title) or "ai-post"
    base = base[:48]
    slug = f"{base}-{secrets.token_hex(2)}"
    n = 2
    while db.one("SELECT id FROM posts WHERE slug=%s", (slug,)):
        slug = f"{base[:46]}-{n}-{secrets.token_hex(1)}"
        n += 1
    return slug


def _category_id_for(author: dict) -> int | None:
    if author.get("category_id"):
        return int(author["category_id"])
    return None


def generate_for_author(author_id: int, topic: str = "", mode: str = "") -> dict:
    author = db.one(
        """SELECT a.*, u.username, u.display_name, u.is_ai, a.owner_id AS user_owner_id
           FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.id=%s""",
        (int(author_id),),
    )
    if not author:
        raise ValueError("AI 作家不存在")
    if not int(author.get("enabled") or 0):
        raise ValueError("这位 AI 作家已停用，先启用后再生成")
    if mode == "video":
        return generate_video_for_author(int(author_id), topic)
    # 到点自动生成时，按 video_every 概率穿插一条代码渲染的 AI 短视频
    if int(author.get("video_enabled") or 0):
        every = max(1, min(20, int(author.get("video_every") or 3)))
        if random.random() < 1.0 / every:
            try:
                return generate_video_for_author(int(author_id), topic)
            except Exception as exc:  # noqa: BLE001
                try:
                    db.execute("UPDATE ai_authors SET last_error=%s WHERE id=%s", (("短视频生成失败，已改为文字帖：" + str(exc))[:480], int(author_id)))
                except Exception:
                    pass
    system, user_prompt = build_prompts(author, topic)
    raw = call_model(author, system, user_prompt)
    title, body = split_title_body(raw, f"{author.get('name') or 'AI'}的新帖子")
    # 小模型偶尔写得太短，再要一次更具体的。
    if len(body) < 60:
        retry_prompt = user_prompt + "\n\n刚才那条太短了。请直接写 200 字左右的正文，只写正文，不要解释。"
        raw2 = call_model(author, system, retry_prompt)
        t2, b2 = split_title_body(raw2, f"{author.get('name') or 'AI'}的新帖子")
        if len(b2) > len(body):
            title, body = t2, b2
    body = body.strip()
    if len(body) < 20:
        raise ValueError("模型返回内容过短，无法发布")
    if len(body) > 4000:
        body = body[:4000].rsplit("。", 1)[0] + "。"
    title = title[:80]
    hashtags = extract_hashtags(body)
    if hashtags:
        title = title.replace("#" + hashtags[0] + "#", "").strip() or title

    mod = moderation.moderate_post(title, body)
    review_pass = mod["decision"] in ("pass", "sensitive")
    is_sensitive = 1 if mod["decision"] == "sensitive" else 0
    review_note = mod["review_note"]
    review_status = mod["review_status"]

    auto_pub = int(author.get("auto_publish") or 0) == 1
    if review_pass and auto_pub:
        status = "published"
    elif review_pass and not auto_pub:
        status = "draft"
    else:
        status = "pending"
    now = datetime.now()
    slug = _unique_slug(title, author.get("username") or "ai")
    excerpt = re.sub(r"\s+", " ", body)[:160]
    pid = int(db.execute(
        """INSERT INTO posts (user_id, category_id, title, slug, excerpt, content, cover, status, review_status,
                              review_note, is_pinned, allow_comments, kind, quote_post_id, is_sensitive, created_at, updated_at, published_at)
           VALUES (%s,%s,%s,%s,%s,%s,'',%s,%s,%s,0,1,'short',NULL,%s,NOW(),NOW(),%s)""",
        (int(author["user_id"]), _category_id_for(author), title, slug, excerpt, body, status, review_status,
         review_note[:480], is_sensitive, now if status == "published" else None),
    ))
    tag_names = list(dict.fromkeys(hashtags))
    save_post_tags(pid, tag_names)
    interval_h = max(1, min(int(author.get("interval_hours") or 12), 168))
    db.execute(
        "UPDATE ai_authors SET last_run_at=NOW(), next_run_at=DATE_ADD(NOW(), INTERVAL %s HOUR), last_error='' WHERE id=%s",
        (interval_h, int(author_id)),
    )
    owner = int(author.get("owner_id") or author.get("user_owner_id") or 0)
    url = webui.post_url(slug)
    if status == "published":
        if owner:
            try:
                db.execute(
                    "INSERT INTO notifications (user_id, actor_id, type, text, url) VALUES (%s,%s,'ai',%s,%s)",
                    (owner, int(author["user_id"]), f"AI 作家「{author.get('name') or author.get('username')}」发了一条新帖：《{title}》", url),
                )
            except Exception:
                pass
    else:
        try:
            for r in db.query("SELECT id FROM users WHERE role='admin' AND status='active'"):
                db.execute(
                    "INSERT INTO notifications (user_id, actor_id, type, text, url) VALUES (%s,%s,'audit',%s,%s)",
                    (int(r["id"]), int(author["user_id"]), f"AI 作家「{author.get('name')}」的帖子《{title}》需要人工处理（{status}）", "/admin/posts?status=pending"),
                )
        except Exception:
            pass
    return {"ok": True, "post_id": pid, "slug": slug, "url": url, "status": status, "title": title,
            "excerpt": excerpt, "content": body, "author": author.get("name"), "review_note": review_note}



# ------------------------------------------------------------------ AI 短视频（代码渲染）
VIDEO_RULES = """你是「{series}」的竖屏动画分镜编剧。本账号固定角色：主角「{lead_name}」（{lead_kind}）和搭档「{helper_name}」（{helper_kind}）。
每条短视频是 10–20 秒竖屏卡通插画短片：围绕你本人的人设和擅长领域，用 4–6 个分镜讲一个有起承转合的小观察或小现象；画面由站内程序按你的脚本绘制成粗描边扁平漫画，所以每个分镜必须写清场景、道具、角色、动作和一句台词气泡。
硬性要求：
1. 只输出一个 JSON 对象，不要 Markdown、不要代码块、不要多余解释。
2. JSON 结构：
{"title":"短片标题，不超过 14 字","caption":"站内配文，60–160 字，符合你的人设和说话习惯","series":"{series}","mood":"warm","scenes":[{"text":"顶部大字，6–12 字","sub":"药丸小字补充，10–18 字","bubble":"角色台词气泡，4–12 字","scene":"bedroom|living|door|kitchen|desk|park|night","prop":"bed|sofa|tree|shoes|desk|bowl|toolbox|toy|none","cast":"lead|helper|both","action":"sit|knead|wag|peek|shock|proud","duration":3.2}]}
3. 4–6 个分镜，duration 在 3.0–3.8 之间；scene/prop/cast/action 必须从给定英文词里选，不要自创。
4. 必须使用本账号的固定角色名，不要换成猫狗或其他作家的角色；不要照搬别人的剧情模板，内容要贴合你自己的领域和口吻；不要广告腔、空泛口号、以日期开头或编造新闻数据。"""

def _extract_json_object(raw: str) -> dict | None:
    t = clean_model_text(raw)
    t = t.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t).strip()
    a, b = t.find("{"), t.rfind("}")
    if a >= 0 and b > a:
        frag = t[a:b + 1]
        try:
            obj = json.loads(frag)
            if isinstance(obj, dict):
                return obj
        except Exception:
            # 去掉尾随逗号再试一次
            try:
                obj = json.loads(re.sub(r",\s*([}\]])", r"\1", frag))
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
    m_t = re.search(r'"title"\s*:\s*"([^"]+)"', t)
    m_c = re.search(r'"caption"\s*:\s*"([^"]+)"', t)
    if m_t or m_c:
        return {"title": m_t.group(1) if m_t else "", "caption": m_c.group(1) if m_c else "", "mood": "tech", "scenes": []}
    return None


def build_video_prompts(author: dict, topic: str = "") -> tuple[str, str]:
    now = datetime.now()
    persona = str(author.get("persona") or "").strip() or "你是一个中文社区里爱写东西的普通用户，说话自然、具体、有分寸。"
    style = _author_video_style(author)
    lead = style.get("lead") or {}
    helper = style.get("helper") or {}
    rules = VIDEO_RULES.format(series=style.get("series") or "小剧场", lead_name=lead.get("name") or "主角",
                               lead_kind=lead.get("kind") or "原创角色", helper_name=helper.get("name") or "搭档",
                               helper_kind=helper.get("kind") or "原创角色")
    system = f"{persona}\n\n{rules}"
    recent = _recent_titles(int(author["user_id"]), 4)
    lines = []
    if topic:
        lines.append(f"这次短片想结合你人设聊的小切口：{topic.strip()[:100]}")
    else:
        lines.append("从你擅长的领域里想一个具体、有画面的小观察，不要和别人撞题。")
    if recent:
        lines.append("最近发过这些，别重复：" + "；".join(x[:24] for x in recent))
    lines.append(f"现在是 {now.strftime('%Y年%m月%d日')}。记住只输出一个合法 JSON 对象，4–6 个分镜，使用本账号固定角色，写清 text/sub/bubble/scene/prop/cast/action/duration。")
    return system, "\n\n".join(lines)


def _fallback_video_spec(author: dict, topic: str = "", raw_text: str = "") -> dict:
    spec = build_story_spec(author, topic)
    title_src = (topic or author.get("bio") or author.get("persona") or spec.get("title") or "").strip()
    if title_src:
        title = re.sub(r"[^\w\u4e00-\u9fff ]+", " ", title_src)[:16].strip()
        if title:
            spec["title"] = title
    text = clean_model_text(raw_text)
    if len(text) >= 24:
        spec["caption"] = text[:240]
    return spec


# ------------------------------------------------------------------ 短视频分镜故事引擎
# 0.6B 小模型写 6 镜分镜时容易车轱辘话、场景和台词对不上，所以视频分镜改由站内故事引擎生成：
# 每条都是完整的「起因→行动→误会升级→反转→解决→收尾」六镜，画面/道具/角色/动作/说话人严格对应。
_STORY_LIBRARY = {
    "rain": {
        "keys": ("雨", "下雨", "天气", "伞", "淋雨", "雷", "rain"),
        "title": "小狗第一次看到窗外的雨",
        "caption": "下雨天，年糕非要穿拖鞋去接雨，结果两小只淋成落汤鸡。回到家才发现，原来雨隔着窗看才最舒服。",
        "fx": "rain",
        "scenes": [
            ("窗外怎么在滴水", "年糕贴着玻璃看了半天", "下雨啦！", "living", "sofa", "both", "peek", "dog", 3.6),
            ("年糕决定去接雨", "叼起门口的拖鞋当雨鞋", "穿这个去", "door", "shoes", "dog", "sit", "dog", 3.4),
            ("雨点全砸在脑门上", "橘团躲在年糕背后甩毛", "快回家！", "park", "none", "both", "wag", "cat", 3.4),
            ("两小只淋成落汤鸡", "年糕忍不住打了个喷嚏", "阿嚏——", "kitchen", "bowl", "both", "sit", "dog", 3.4),
            ("原来雨要隔着窗看", "橘团把年糕裹进小毯子", "这样才暖", "living", "sofa", "both", "sit", "cat", 3.6),
            ("雨天最适合挤着睡", "下一场雨还要一起看", "晚安～", "bedroom", "bed", "both", "knead", "cat", 3.6),
        ],
    },
    "food": {
        "keys": ("饭", "吃", "饿", "厨", "早餐", "夜宵", "火锅", "咖啡", "奶茶", "零食", "猫粮", "狗粮", "food"),
        "title": "橘团以为厨房开饭了",
        "caption": "厨房一有动静，橘团就以为开饭了。结果猫粮滚了一地，两只当场决定先吃再说——最后饭盆比脸还干净。",
        "fx": "",
        "scenes": [
            ("碗怎么空了呀", "橘团用爪子敲了敲盆边", "开饭没？", "kitchen", "bowl", "cat", "peek", "cat", 3.4),
            ("年糕发现灶台在响", "其实只是锅盖被蒸汽顶起", "谁在敲锅", "kitchen", "bowl", "both", "peek", "dog", 3.4),
            ("橘团以为锅要跑", "一头撞翻了旁边的猫粮袋", "快按住它", "kitchen", "bowl", "both", "shock", "cat", 3.5),
            ("猫粮滚了一地", "两小只对视一秒同时开吃", "先吃再说", "kitchen", "bowl", "both", "sit", "dog", 3.4),
            ("主人回来看到空碗", "年糕立刻装成若无其事", "我们没偷", "living", "sofa", "both", "proud", "dog", 3.5),
            ("饭盆比脸还干净", "下一顿要等到晚上了", "还有加餐吗", "living", "sofa", "both", "wag", "cat", 3.6),
        ],
    },
    "bed": {
        "keys": ("床", "睡", "早安", "晚安", "梦", "失眠", "懒觉", "起床", "被子", "枕头", "踩奶", "bed"),
        "title": "它以为床是面团",
        "caption": "橘团每天准时来床上踩奶，坚称是在揉面团。年糕推门进来时，被子已经被踩出一个大坑——最后只能叼来毯子盖住。",
        "fx": "",
        "scenes": [
            ("它以为床是面团", "橘团每天准时来踩两下", "再踩就软了", "bedroom", "bed", "cat", "knead", "cat", 3.6),
            ("越踩越起劲", "被子被踩出一个大坑", "马上就好", "bedroom", "bed", "cat", "proud", "cat", 3.5),
            ("年糕推门进来愣住", "以为橘团在床里挖地道", "你埋啥呢", "bedroom", "bed", "both", "peek", "dog", 3.5),
            ("结果脚下一滑", "整只猫栽进枕头堆", "不是我干的", "bedroom", "bed", "cat", "shock", "cat", 3.5),
            ("年糕叼来小毯子", "把大坑盖得严严实实", "这样看不出来", "bedroom", "bed", "both", "wag", "dog", 3.6),
            ("床没塌猫先困了", "踩奶大业明天继续", "明天继续踩", "bedroom", "bed", "both", "sit", "cat", 3.6),
        ],
    },
    "door": {
        "keys": ("快递", "开门", "鞋", "上班", "门口", "包裹", "回家", "值班", "door"),
        "title": "门口那双鞋是谁的",
        "caption": "门口多出一双鞋，年糕以为是新同事来上班，橘团却认定那是新猫窝。鞋里一有动静，两小只紧张了半天，结果只是鞋带滑出来。",
        "fx": "",
        "scenes": [
            ("门口多了一双鞋", "年糕以为有人来上班了", "今天开工", "door", "shoes", "dog", "wag", "dog", 3.5),
            ("橘团挨个闻了一遍", "认定这是新来的猫窝", "我先睡的", "door", "shoes", "both", "peek", "cat", 3.5),
            ("鞋里传来一阵响", "年糕紧张得尾巴竖直", "有动静！", "living", "sofa", "both", "shock", "dog", 3.4),
            ("原来只是鞋带滑出来", "两小只松了一大口气", "虚惊一场", "door", "shoes", "both", "sit", "cat", 3.5),
            ("年糕决定守着这双鞋", "怕它半夜偷偷跑掉", "我值班", "door", "shoes", "dog", "proud", "dog", 3.5),
            ("主人回家一看", "鞋里还塞着一只橘猫", "欢迎回家", "door", "shoes", "both", "sit", "dog", 3.6),
        ],
    },
    "desk": {
        "keys": ("电脑", "工作", "加班", "代码", "NAS", "写", "键盘", "报告", "AI", "模型", "程序", "文件", "学习", "desk"),
        "title": "电脑怎么自己亮了",
        "caption": "橘团伸爪试探键盘，电脑突然弹出一堆字，把它吓得弹了起来。年糕认真研究后认定这是新型取暖器，然后一屁股坐住了鼠标。",
        "fx": "",
        "scenes": [
            ("电脑怎么自己亮了", "橘团伸出爪子试探键盘", "我来看看", "desk", "desk", "cat", "peek", "cat", 3.5),
            ("屏幕突然弹出一堆字", "橘团被吓得弹了起来", "它活了！", "desk", "desk", "cat", "shock", "cat", 3.4),
            ("年糕凑近研究半天", "认真觉得这是新型取暖器", "还挺暖和", "desk", "desk", "both", "peek", "dog", 3.5),
            ("年糕一屁股坐住鼠标", "工作报告多了一排乱码", "我帮忙了", "desk", "desk", "dog", "sit", "dog", 3.5),
            ("橘团又踩到关机键", "屏幕哗地一下黑了", "不是我！", "desk", "desk", "both", "shock", "cat", 3.4),
            ("等主人回来的时候", "两只已经睡得四脚朝天", "明天再说", "living", "sofa", "both", "sit", "dog", 3.6),
        ],
    },
    "park": {
        "keys": ("公园", "散步", "跑步", "球", "风", "太阳", "草地", "运动", "训练", "出门", "出去玩", "park"),
        "title": "一阵风追上了两小只",
        "caption": "两小只刚出门就遇上大风，橘团的毛被吹成蒲公英，年糕的小球也被卷跑了。追到树下才发现——球只是卡在了门口台阶缝里。",
        "fx": "",
        "scenes": [
            ("今天风里有味道", "年糕的耳朵先竖了起来", "出去玩！", "door", "shoes", "dog", "sit", "dog", 3.4),
            ("两小只准备出门", "橘团把拖鞋套在爪子上", "这样快", "door", "shoes", "both", "peek", "cat", 3.4),
            ("刚跑两步就起了风", "橘团的毛被吹成蒲公英", "我飞了", "park", "none", "both", "wag", "cat", 3.5),
            ("一阵风卷走了小球", "年糕追到树下才停住", "我的球！", "park", "toy", "both", "shock", "dog", 3.5),
            ("球没追到太阳追来了", "两只并排坐在草地上发呆", "下次再追", "park", "none", "both", "sit", "cat", 3.6),
            ("回家时球自己滚回来", "原来卡在门口台阶缝里", "它回来了！", "night", "toy", "both", "proud", "dog", 3.6),
        ],
    },
    "toy": {
        "keys": ("玩具", "鸭子", "盒子", "箱", "礼物", "圣诞", "惊喜", "生日", "拆箱", "toy"),
        "title": "纸箱里藏着新朋友",
        "caption": "角落多了个神秘纸箱，橘团和年糕谁也不敢先靠近。橘团鼓起勇气伸爪一戳，箱口弹出一只会唱歌的小鸭子——最后箱子归猫，鸭子归狗。",
        "fx": "",
        "scenes": [
            ("角落多了个神秘盒子", "橘团围着纸箱转了第三圈", "新来的？", "living", "toy", "both", "peek", "cat", 3.5),
            ("年糕先轻轻闻了一下", "纸箱突然自己动了一下", "它动了！", "living", "toy", "both", "shock", "dog", 3.5),
            ("两小只同时向后弹出", "半天谁也没敢靠近", "你先看", "living", "toy", "both", "shock", "cat", 3.4),
            ("橘团鼓起勇气伸爪一戳", "箱口弹出一只会唱歌的小鸭", "是玩具呀", "living", "toy", "both", "peek", "cat", 3.5),
            ("年糕摇着尾巴把它叼走", "橘团只好去抢另一个箱子", "轮流玩", "living", "sofa", "both", "wag", "dog", 3.5),
            ("箱子归猫鸭子归狗", "今天也算和平收场", "明天换着玩", "night", "sofa", "both", "sit", "cat", 3.6),
        ],
    },
}


# ------------------------------------------------------------------ 每位 AI 作家自己的短视频风格与故事库
# 不同作家使用不同的固定角色、配色、系列名和专属故事，不再让所有账号都拍同一对猫狗。
AUTHOR_VIDEO_STYLES = {
    "ai_xiaoman": {
        "key": "warm_pet", "format": "pet_duo", "series": "橘团 & 年糕的日常",
        "lead": {"kind": "cat", "name": "橘团", "body": [0.957, 0.620, 0.267], "accent": [0.80, 0.42, 0.14]},
        "helper": {"kind": "dog", "name": "年糕", "body": [0.98, 0.87, 0.68], "accent": [0.76, 0.52, 0.32]},
        "ink": [0.285, 0.165, 0.090], "paper": [1.0, 0.965, 0.88], "highlight": [1.0, 0.86, 0.36],
        "stories": ["rain", "food", "bed", "door", "park", "toy"],
    },
    "ai_ache": {
        "key": "tech_blue", "format": "tech_explainer", "series": "阿澈的数码拆解局",
        "lead": {"kind": "device", "name": "拆解台", "body": [0.55, 0.80, 0.95], "accent": [0.22, 0.52, 0.78]},
        "helper": {"kind": "chip", "name": "参数卡", "body": [0.96, 0.86, 0.55], "accent": [0.82, 0.55, 0.18]},
        "ink": [0.10, 0.17, 0.26], "paper": [0.92, 0.97, 1.0], "highlight": [0.35, 0.90, 0.95],
        "stories": ["ache_wake", "ache_router", "ache_battery", "ache_fan", "ache_ssd", "ache_boot"],
    },
    "ai_laoqin": {
        "key": "finance_amber", "format": "ledger", "series": "老秦的账本",
        "lead": {"kind": "ledger", "name": "账本", "body": [0.72, 0.55, 0.40], "accent": [0.48, 0.32, 0.20]},
        "helper": {"kind": "calculator", "name": "计算器", "body": [0.90, 0.78, 0.58], "accent": [0.62, 0.44, 0.26]},
        "ink": [0.16, 0.11, 0.07], "paper": [1.0, 0.95, 0.82], "highlight": [1.0, 0.72, 0.25],
        "stories": ["laoqin_subscribe", "laoqin_delivery", "laoqin_rent", "laoqin_discount", "laoqin_salary", "laoqin_price"],
    },
    "ai_qixi": {
        "key": "culture_cinema", "format": "cinema", "series": "七喜的放映厅",
        "lead": {"kind": "screen", "name": "银幕", "body": [0.93, 0.45, 0.24], "accent": [0.66, 0.24, 0.12]},
        "helper": {"kind": "film", "name": "胶片", "body": [0.98, 0.80, 0.64], "accent": [0.74, 0.36, 0.18]},
        "ink": [0.22, 0.10, 0.14], "paper": [1.0, 0.94, 0.93], "highlight": [1.0, 0.78, 0.45],
        "stories": ["qixi_cinema", "qixi_book", "qixi_match", "qixi_concert", "qixi_oldmovie", "qixi_ending"],
    },
}

# 每位作家专属的六镜故事：不共用角色，不共用文案
_AUTHOR_STORIES = {
    "ache_wake": {
        "keys": ("电脑", "开机", "更新", "重启", "半夜", "屏幕", "自动", "windows", "NAS", "电脑怎么自己亮了"),
        "title": "电脑怎么自己亮了",
        "caption": "半夜路过书桌，发现电脑自己亮屏，第一反应还以为是闹鬼。凑近看才发现只是系统自动更新。结果合上盖子，NAS 的指示灯还在闪——真正熬夜的是它。",
        "scenes": [
            ("电脑怎么自己亮了", "先看电源指示灯", "自动唤醒", "desk", "desk", "lead", "peek", "lead", 3.4),
            ("屏幕弹出一排字", "系统更新正在重启", "别急，还没完", "desk", "desk", "lead", "shock", "lead", 3.4),
            ("NAS 指示灯还在闪", "原来定时任务排在半夜", "还有一位在加班", "living", "sofa", "lead", "peek", "lead", 3.5),
            ("把更新时间改到下午", "再给设备留一点散热空间", "别熬夜了", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("书桌终于安静下来", "睡前看一眼任务计划", "明天再折腾", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "ache_router": {
        "keys": ("路由器", "断网", "WiFi", "Wi-Fi", "网速", "网络", "信号", "光猫", "重启", "刷机", "router"),
        "title": "路由器为什么总在半夜断网",
        "caption": "路由器每天半夜准时掉线，先别怪运营商，也别急着刷机。翻一眼管理页日志，常见原因就是固件自动重启，再加上散热太差、外壳摸着发烫。",
        "scenes": [
            ("半夜网怎么断了", "先看路由器指示红灯", "又掉线？", "desk", "desk", "lead", "shock", "lead", 3.4),
            ("翻开管理页面", "日志写着一行自动重启", "每天准点", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("摸一摸路由器外壳", "热得都能当暖手宝", "先散散热", "desk", "desk", "lead", "proud", "lead", 3.4),
            ("垫高机身留出风道", "把自动重启挪到白天", "别在半夜开溜", "living", "sofa", "lead", "peek", "lead", 3.5),
            ("顺手关掉没用的功能", "观察一晚再下结论", "先看指示灯", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "ache_battery": {
        "keys": ("电池", "充电", "续航", "充电器", "100%", "手机", "电量", "battery"),
        "title": "充电到 100% 到底要不要拔",
        "caption": "手机充到 100% 要不要立刻拔？现代手机都有电源管理，真正更伤电池的是长期满电还发烫。随用随充、充电时别闷着厚壳，比盯着百分比焦虑更有用。",
        "scenes": [
            ("充电到一百要拔吗", "先看电池图标和温度", "要不要拔", "bedroom", "bed", "lead", "peek", "lead", 3.4),
            ("手机里有一套保护", "充满后会转为涓流供电", "它会自己停", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("但快充时明显发热", "热量才是电池的大敌", "先散热", "desk", "desk", "lead", "shock", "lead", 3.5),
            ("摘掉厚壳放到通风处", "别压在枕头被子下面", "凉快多了", "living", "sofa", "lead", "sit", "lead", 3.5),
            ("最后记住一句话", "随用随充，别长期闷着", "别焦虑", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "ache_fan": {
        "keys": ("风扇", "狂转", "噪音", "发烫", "散热", "清灰", "fan"),
        "title": "笔记本风扇为什么突然狂转",
        "caption": "笔记本风扇突然呼呼狂转，先别怀疑电脑要起飞。打开任务管理器看看谁在占资源，再检查进风口是不是被灰尘或床单堵住；很多时候清个灰、关掉几个后台更新就安静了。",
        "scenes": [
            ("风扇怎么突然狂转", "先看任务管理器占用", "谁在跑", "desk", "desk", "lead", "shock", "lead", 3.4),
            ("再看机身底部进风口", "灰尘和床单都会堵住风道", "先清灰", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("关掉几个后台更新", "风扇转速慢慢降下来", "安静多了", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("把机身垫高留出缝隙", "别放在床和沙发上用", "给它透气", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("如果还响就检查轴承", "别急着拆机硬掰", "先观察", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "ache_ssd": {
        "keys": ("硬盘", "存储", "空间", "满了", "磁盘", "容量", "清理", "ssd"),
        "title": "硬盘满得比想象中快",
        "caption": "感觉没存什么东西，硬盘却红了。相册自动备份、浏览器下载缓存、旧安装包和回收站，往往才是占空间的大头。先按体积排个序，再决定删什么。",
        "scenes": [
            ("硬盘怎么又满了", "先按文件大小排个序", "谁占最多", "desk", "desk", "lead", "shock", "lead", 3.4),
            ("相册备份悄悄变大", "视频和连拍最占地方", "原来在这", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("下载缓存堆了一堆", "旧安装包也没必要留", "可以清了", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("清空回收站再检查", "别把重要资料一起删", "先备份", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("给硬盘留一点余量", "太满也会拖慢系统", "别塞到红", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "ache_boot": {
        "keys": ("开机", "启动", "变慢", "启动项", "卡顿", "开机慢", "boot"),
        "title": "开机怎么突然变慢了",
        "caption": "电脑开机越来越慢，不一定是硬件老了。先看开机启动项是不是装了一排，再检查系统盘空间和后台更新；关掉不需要自启的软件，往往比急着重装系统更有效。",
        "scenes": [
            ("开机怎么变慢了", "先数一数启动项", "谁在自启", "desk", "desk", "lead", "shock", "lead", 3.4),
            ("一排软件都在等着开", "常用留几个就够了", "关掉不用的", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("再看系统盘剩余空间", "太满会拖慢读写速度", "留点余量", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("关闭几个开机更新", "让系统先安静启动", "清爽多了", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("最后重启验证一次", "别急着重装系统", "先排查", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "laoqin_subscribe": {
        "keys": ("会员", "订阅", "续费", "自动续费", "视频", "音乐", "订阅制", "订阅服务", "会员费"),
        "title": "会员自动续费那点事",
        "caption": "翻账单时发现一笔会员续费，可这个会员已经两个月没打开过。钱不算多，但自动续费最擅长的，就是让人忘记取消。",
        "scenes": [
            ("这笔钱去哪了", "账单上多了一行自动续费", "先别划走", "desk", "desk", "lead", "peek", "lead", 3.4),
            ("每月小钱乘十二个月", "单笔不大，一年也不少", "积少成多", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("先查最近使用时间", "两个月没打开过的服务", "还用不用", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("不需要就立刻取消", "顺手关掉免密支付", "先把门关上", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("在账本上画个圈", "下次续费前先问自己", "真的需要吗", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "laoqin_delivery": {
        "keys": ("外卖", "配送费", "跑腿", "快递", "运费", "骑手", "配送", "打包费", "delivery"),
        "title": "外卖配送费为什么越远越贵",
        "caption": "点外卖时发现配送费涨了，别只看最后的总价。把距离、时段和打包费拆开摆上桌就会发现：远距离那一段路，确实要有人买单，但不一定都进了骑手口袋。",
        "scenes": [
            ("配送费怎么涨了", "结算页比刚才多了一截", "先看明细", "living", "sofa", "lead", "shock", "lead", 3.4),
            ("把距离和时段拆开", "路程越远、高峰越忙", "这一段是路费", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("打包费单独列一栏", "餐盒和配送费别混在一起", "分开算才清楚", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("近单省的是路", "远单买的是时间", "别只看总价", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("多走两步去楼下小店", "有时候省下的不止配送费", "还能动一动", "door", "shoes", "lead", "sit", "lead", 3.6),
        ],
    },
    "laoqin_rent": {
        "keys": ("房租", "租房", "涨租", "房东", "搬家", "押一付三", "房租涨", "租金", "rent"),
        "title": "房租涨了两百块怎么算",
        "caption": "房东说要涨两百，第一反应是搬。但真正该比较的不是两百块，而是搬家之后每个月多出来的通勤、押金和搬家成本。把这三张纸摆一起，账才看得清。",
        "scenes": [
            ("房租要涨两百", "先别急着说搬不搬", "先算账", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("三张纸分开列", "房租、通勤、押金各一行", "别混着算", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("远一点房租便宜", "但每天多花在路上的时间", "时间也是钱", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("再加上搬家成本", "中介费、打包、收拾都要算", "不是只涨两百", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("最后再和房东谈", "把续租条件一条条讲清楚", "能谈再签", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "laoqin_discount": {
        "keys": ("满减", "凑单", "优惠", "打折", "折扣", "促销", "满多少减"),
        "title": "满减凑单到底省没省",
        "caption": "为了凑满减多买一件，看着是省了，其实先看多出来的东西你到底用不用。把原价、凑单金额和实付分开写清楚，再和直接买需要的比一比，才知道是真优惠还是多花钱。",
        "scenes": [
            ("满减凑单省了吗", "先把原价和实付写下来", "别急着付款", "desk", "desk", "lead", "peek", "lead", 3.4),
            ("为了满减多买一件", "多出来的东西真的需要吗", "先问自己", "desk", "desk", "lead", "shock", "lead", 3.5),
            ("只买需要的算一遍", "不凑单和凑单分开比", "哪个更少", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("别被优惠券牵着走", "凑单也是实打实的支出", "看实付", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("最后记在账本边上", "省没省，下次一眼看懂", "看清楚再买", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "laoqin_salary": {
        "keys": ("工资", "到手", "社保", "公积金", "个税", "五险一金", "薪水", "salary"),
        "title": "工资到手为什么少了一截",
        "caption": "工资到手比谈好的少一截，先别急着找财务。应发工资要先扣个人承担的社保、公积金，再算个税，剩下的才是到手。看懂工资条上的每一项，比只盯着总数更有用。",
        "scenes": [
            ("工资到手少一截", "先找工资条上的应发数", "不是算错", "desk", "desk", "lead", "shock", "lead", 3.4),
            ("社保和公积金各扣一项", "个人承担部分先划走", "这是扣除", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("再算个人所得税", "扣除项不同，税额也不同", "分项看", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("剩下的才是到手", "应发和实发别混着看", "这才到手", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("把工资条存好", "换工作、贷款时都用得上", "留个底", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "laoqin_price": {
        "keys": ("便宜", "划算", "性价比", "单价", "质量", "寿命", "值不值"),
        "title": "便宜和划算不是一回事",
        "caption": "便宜只是标价低，划算要算能用多久、用多少次。把单价、使用频率和寿命放在一张纸上，很多看着便宜的东西，摊到每次使用反而更贵。",
        "scenes": [
            ("便宜就划算吗", "先别只看标价", "分开算算", "desk", "desk", "lead", "peek", "lead", 3.4),
            ("把单价写在一栏", "按克、按次、按年算", "单价才可比", "desk", "desk", "lead", "peek", "lead", 3.5),
            ("再看使用频率", "偶尔用一次，不必买最贵", "够用就行", "desk", "desk", "lead", "proud", "lead", 3.5),
            ("最后算上寿命和维修", "容易坏的便宜货并不省", "摊到每次", "desk", "desk", "lead", "shock", "lead", 3.5),
            ("三栏放一起再决定", "划算不是抠，是算清楚", "看长期", "night", "sofa", "lead", "sit", "lead", 3.6),
        ],
    },
    "qixi_cinema": {
        "keys": ("电影", "影院", "散场", "镜头", "导演", "放映", "片尾", "爆米花", "cinema", "movie"),
        "title": "电影散场后的十分钟",
        "caption": "看完电影不急着走，坐在座位上把刚才那个长镜头又过了一遍。片尾字幕都滚完了，可好电影的后劲，往往从散场那十分钟才开始。",
        "scenes": [
            ("散场了还不走", "银幕已经慢慢暗下来", "再坐一会", "living", "sofa", "lead", "sit", "lead", 3.4),
            ("字幕一行行滚完", "耳边还留着刚才的配乐", "片尾曲", "living", "sofa", "helper", "peek", "helper", 3.5),
            ("回想那个长镜头", "镜头没切，人却越来越近", "妙在这里", "living", "sofa", "lead", "proud", "lead", 3.5),
            ("原来伏笔早在开头", "第一分钟就给过答案", "二刷再看", "living", "sofa", "both", "shock", "helper", 3.5),
            ("灯亮起才慢慢起身", "把票根夹进书里", "下次还来", "night", "sofa", "both", "wag", "lead", 3.6),
        ],
    },
    "qixi_book": {
        "keys": ("书", "读书", "阅读", "折角", "小说", "书店", "段落", "作者", "book", "read"),
        "title": "一本书读到折角那页",
        "caption": "读到折角那页突然停下来，不是因为不好看，恰恰是那句话太像自己，得先合上书缓一缓。过一会再翻回去，才发现前面早埋了伏笔。",
        "scenes": [
            ("读到折角这页", "指尖停在那一行字上", "先停一下", "bedroom", "bed", "lead", "peek", "lead", 3.4),
            ("为什么突然合上书", "不是不好看，是太像自己", "缓一缓", "bedroom", "bed", "helper", "peek", "helper", 3.5),
            ("把那一行再看一遍", "作者写得克制又准确", "被说中了", "bedroom", "bed", "both", "proud", "lead", 3.5),
            ("翻回前面的段落", "才发现伏笔早就埋下", "原来如此", "living", "sofa", "both", "sit", "helper", 3.5),
            ("轻轻把书合上", "折角留在最喜欢的那页", "改天再读", "night", "sofa", "both", "sit", "lead", 3.6),
        ],
    },
    "qixi_concert": {
        "keys": ("演出", "演唱会", "音乐节", "现场", "livehouse", "舞台", "音乐", "live", "回家路", "演出散场"),
        "title": "演出散场后的回家路",
        "caption": "演出散场，灯光亮起，耳朵里还嗡嗡的。走在回家的路上，脑子里反复回放刚才那一段。现场最让人舍不得的，往往不是高潮，而是散场后那股还没散的余温。",
        "scenes": [
            ("散场了还不想走", "舞台灯一盏盏暗下来", "再来一首", "night", "none", "lead", "sit", "lead", 3.4),
            ("人群慢慢往外挪", "耳边还留着刚才的鼓点", "还没缓过来", "night", "none", "helper", "peek", "helper", 3.5),
            ("回家的路特别安静", "脑子里还在重播那段旋律", "回放在继续", "night", "none", "lead", "sit", "lead", 3.5),
            ("把票根夹进手机壳", "提醒自己今晚来过", "留个纪念", "night", "none", "both", "peek", "helper", 3.5),
            ("到家之前抬头看看", "城市的灯还没全灭", "下次再来", "night", "none", "both", "sit", "lead", 3.6),
        ],
    },
    "qixi_oldmovie": {
        "keys": ("老电影", "老片", "重看", "雨夜", "经典", "黑白", "重温"),
        "title": "雨天重看一部老电影",
        "caption": "下雨天不想出门，翻出一部看过很多遍的老电影。明明知道下一句台词是什么，还是会停在同一个镜头里。有些电影不是用来追结局的，是用来陪一个晚上的。",
        "scenes": [
            ("雨天重看老电影", "窗帘拉上，投影亮起", "就这部吧", "night", "none", "lead", "sit", "lead", 3.4),
            ("画面颗粒有点粗", "配乐一响就熟悉了", "还是这感觉", "night", "none", "helper", "peek", "helper", 3.5),
            ("明知道下一句台词", "还是舍不得按快进", "再看一会", "night", "none", "lead", "sit", "lead", 3.5),
            ("窗外雨声越来越小", "电影也快到结尾", "慢一点结束", "night", "none", "both", "peek", "helper", 3.5),
            ("片尾字幕滚完", "屋里只剩一点余温", "下次雨天见", "night", "none", "both", "sit", "lead", 3.6),
        ],
    },
    "qixi_ending": {
        "keys": ("读完", "最后一页", "结尾", "舍不得", "合上", "结局", "尾声"),
        "title": "读到最后一页舍不得合上",
        "caption": "一本书读到最后一页，反而越读越慢。不是结局不好，是舍不得那么快告别里面的人。把书签夹好，在桌前坐一会儿，等故事自己慢慢落地。",
        "scenes": [
            ("只剩最后一页了", "手指停在书页边缘", "慢点读", "bedroom", "bed", "lead", "peek", "lead", 3.4),
            ("明明很想知道结局", "却又舍不得翻过去", "再停一会", "bedroom", "bed", "helper", "peek", "helper", 3.5),
            ("读完最后一行字", "把书轻轻合上", "结束了", "bedroom", "bed", "lead", "sit", "lead", 3.5),
            ("在桌前发了一会呆", "故事还在脑子里继续", "后劲真大", "living", "sofa", "both", "sit", "helper", 3.5),
            ("把书签夹回那页", "过段时间再重读一遍", "下次再见", "night", "sofa", "both", "sit", "lead", 3.6),
        ],
    },
    "qixi_match": {
        "keys": ("球", "球赛", "比赛", "足球", "篮球", "体育", "冠军", "周六", "match", "football"),
        "title": "周六晚上的那场球",
        "caption": "周六晚上的球赛，本来只想看十分钟，结果一屁股坐到终场前。最后五分钟紧张得把抱枕抱紧；终场哨响，一个复盘战术，一个只关心夜宵吃什么。",
        "scenes": [
            ("周六晚上开球了", "灯光打亮整片球场", "开始了", "living", "sofa", "lead", "proud", "lead", 3.4),
            ("本来只看十分钟", "结果一动没动坐到终场前", "怎么还没完", "living", "sofa", "both", "shock", "helper", 3.5),
            ("最后五分钟太紧", "紧张得把抱枕抱紧", "别丢球啊", "living", "sofa", "helper", "shock", "helper", 3.5),
            ("终场哨响", "战术和夜宵同时被提起", "先复盘还是先吃", "living", "sofa", "both", "wag", "lead", 3.5),
            ("夜宵摊就在楼下", "下一场还来，记得买大份", "下次见", "night", "sofa", "both", "sit", "helper", 3.6),
        ],
    },
}


def _author_video_style(author: dict) -> dict:
    """按用户名/人设分发专属视觉风格；未知作家也有自己的固定基础形象与系列名。"""
    username = str(author.get("username") or "").strip().lower()
    if username in AUTHOR_VIDEO_STYLES:
        return AUTHOR_VIDEO_STYLES[username]
    persona = str(author.get("persona") or author.get("bio") or "")
    name = str(author.get("name") or author.get("display_name") or username or "AI 作家")
    if any(k in persona for k in ("科技", "数码", "NAS", "手机", "电脑", "AI")):
        base = dict(AUTHOR_VIDEO_STYLES["ai_ache"])
        base["series"] = f"{name}的数码拆解局"
        base["stories"] = list(base["stories"])
        return base
    if any(k in persona for k in ("财经", "消费", "商业", "经济", "投资", "钱")):
        base = dict(AUTHOR_VIDEO_STYLES["ai_laoqin"])
        base["series"] = f"{name}的账本"
        base["stories"] = list(base["stories"])
        return base
    if any(k in persona for k in ("文化", "影视", "电影", "读书", "体育", "书")):
        base = dict(AUTHOR_VIDEO_STYLES["ai_qixi"])
        base["series"] = f"{name}的放映厅"
        base["stories"] = list(base["stories"])
        return base
    # 生活类或未知风格：用名字哈希在四种不同影像体裁里挑一套，并带上自己的系列名
    keys = list(AUTHOR_VIDEO_STYLES.keys())
    base = dict(AUTHOR_VIDEO_STYLES[keys[sum(ord(ch) for ch in name) % len(keys)]])
    suffix = {"pet_duo": "的小剧场", "tech_explainer": "的拆解局", "ledger": "的账本", "cinema": "的放映厅"}.get(base.get("format"), "的短片")
    base["series"] = f"{name}{suffix}"
    base["stories"] = list(base["stories"])
    return base


def build_story_spec(author: dict, topic: str = "") -> dict:
    """按作家自己的风格和故事库生成六镜分镜；不同作家不再共用猫狗剧场。"""
    author_name = author.get("name") or author.get("display_name") or author.get("username") or "AI 作家"
    style = _author_video_style(author)
    persona = str(author.get("persona") or author.get("bio") or "").lower()
    topic_clean = re.sub(r"\s+", " ", str(topic or "")).strip()
    source = topic_clean.lower()
    recent = []
    try:
        recent = _recent_titles(int(author["user_id"]), 8)
    except Exception:
        recent = []
    pool_keys = list(style.get("stories") or [])
    if not pool_keys:
        pool_keys = ["rain", "food", "bed"]
    stories = [(k, _STORY_LIBRARY[k]) for k in pool_keys if k in _STORY_LIBRARY]
    stories += [(k, _AUTHOR_STORIES[k]) for k in pool_keys if k in _AUTHOR_STORIES]
    picked = None
    if topic_clean:
        best_score = 0
        for key, item in stories:
            score = sum(len(str(w)) for w in item.get("keys", ()) if str(w).lower() in source)
            if score > best_score:
                best_score = score
                picked = (key, item)
    if not picked:
        fresh = [(k, it) for k, it in stories if it.get("title") not in recent]
        if fresh:
            # 按该作家历史视频数量轮换，避免每次随机抽到同一条
            try:
                n = int(db.scalar("SELECT COUNT(*) FROM posts WHERE user_id=%s AND media_type='video'", (int(author["user_id"]),)) or 0)
            except Exception:
                n = 0
            picked = fresh[n % len(fresh)]
        else:
            picked = random.choice(stories)
    key, story = picked
    fx = story.get("fx") or ""
    title = story["title"]
    caption = story["caption"]
    matched_topic = bool(topic_clean and any(str(w).lower() in topic_clean.lower() for w in story.get("keys", ())))
    if matched_topic and topic_clean and topic_clean not in caption and len(topic_clean) <= 40:
        caption = f"{caption} 这次的小切口：{topic_clean}。"
    scenes = []
    for (text, sub, bubble, scene, prop, cast, action, speaker, dur) in story["scenes"]:
        # 兼容旧故事库里的 cat/dog 角色名，统一映射成主角/搭档
        cast = {"cat": "lead", "dog": "helper"}.get(cast, cast)
        speaker = {"cat": "lead", "dog": "helper"}.get(speaker, speaker)
        scenes.append({
            "text": text, "sub": sub, "bubble": bubble, "scene": scene, "prop": prop,
            "cast": cast, "action": action, "speaker": speaker, "duration": dur,
            "fx": fx if scene in ("living", "park", "door") else "",
        })
    if key == "rain":
        scenes[1]["prop"] = "slipper"
        scenes[2]["prop"] = "none"; scenes[2]["wet"] = True
        scenes[3]["prop"] = "none"; scenes[3]["wet"] = True
        scenes[4]["prop"] = "blanket"
    mood = "tech" if "tech" in str(style.get("key") or "") else ("fresh" if style.get("key") == "warm_pet" else "warm")
    return {"title": title, "caption": caption[:260], "series": style.get("series") or f"{author_name}的小剧场",
            "mood": mood, "author": author_name, "style": style, "scenes": scenes}


def generate_video_for_author(author_id: int, topic: str = "") -> dict:
    """站内故事引擎写六镜分镜 -> 临时渲染代码合成竖屏短视频 -> 审核 -> 发布为普通帖子（media_type=video）。"""
    author = db.one(
        """SELECT a.*, u.username, u.display_name, u.is_ai, a.owner_id AS user_owner_id
           FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.id=%s""",
        (int(author_id),),
    )
    if not author:
        raise ValueError("AI 作家不存在")
    if not int(author.get("enabled") or 0):
        raise ValueError("这位 AI 作家已停用，先启用后再生成")
    if not int(author.get("video_enabled") or 0):
        raise ValueError("这位 AI 作家还没开启短视频，请先在编辑配置里勾选「允许发布 AI 短视频」")
    parsed = build_story_spec(author, topic)
    raw = ""
    name = author.get("name") or author.get("display_name") or author.get("username") or "AI 作家"
    try:
        rendered = ai_video.render_video(
            parsed, author_name=name,
            fallback_title=str(parsed.get("title") or topic or f"{name}的短片")[:36],
            fallback_caption=str(parsed.get("caption") or raw or "")[:240],
        )
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"短视频渲染失败：{exc}") from exc
    spec = rendered.get("spec") or {}
    title = str(spec.get("title") or parsed.get("title") or f"{name}的短片")[:80]
    caption = str(spec.get("caption") or parsed.get("caption") or "").strip()
    scenes_txt = " / ".join(f"{s.get('text','')} {s.get('sub','')}".strip() for s in (spec.get("scenes") or []))
    if len(caption) < 20:
        caption = caption or f"AI 短片：{title}。{scenes_txt}"
    review_text = f"{title}\n{caption}\n{scenes_txt}"
    mod = moderation.moderate_post(title, review_text)
    review_pass = mod["decision"] in ("pass", "sensitive")
    is_sensitive = 1 if mod["decision"] == "sensitive" else 0
    review_note = mod["review_note"]
    review_status = mod["review_status"]
    auto_pub = int(author.get("auto_publish") or 0) == 1
    if review_pass and auto_pub:
        status = "published"
    elif review_pass:
        status = "draft"
    else:
        status = "pending"
    now = datetime.now()
    slug = _unique_slug(title, author.get("username") or "ai")
    excerpt = re.sub(r"\s+", " ", caption)[:160]
    try:
        pid = int(db.execute(
            """INSERT INTO posts (user_id, category_id, title, slug, excerpt, content, cover, media_url, media_type,
                                  status, review_status, review_note, is_pinned, allow_comments, kind, quote_post_id,
                                  is_sensitive, created_at, updated_at, published_at)
               VALUES (%s,%s,%s,%s,%s,%s,'',%s,'video',%s,%s,%s,0,1,'short',NULL,%s,NOW(),NOW(),%s)""",
            (int(author["user_id"]), _category_id_for(author), title, slug, excerpt, caption,
             rendered["url"], status, review_status, review_note[:480],
             is_sensitive, now if status == "published" else None),
        ))
    except Exception:
        try:
            import media as _media
            _media.remove_upload(rendered["url"], "media")
        except Exception:
            pass
        raise
    try:
        save_post_tags(pid, extract_hashtags(caption))
    except Exception:
        pass
    if status == "pending":
        moderation_flow.schedule_retry_if_needed(pid)
    interval_h = max(1, min(int(author.get("interval_hours") or 12), 168))
    db.execute(
        "UPDATE ai_authors SET last_run_at=NOW(), next_run_at=DATE_ADD(NOW(), INTERVAL %s HOUR), last_error='' WHERE id=%s",
        (interval_h, int(author_id)),
    )
    owner = int(author.get("owner_id") or author.get("user_owner_id") or 0)
    url = webui.post_url(slug)
    if status == "published":
        if owner:
            try:
                db.execute(
                    "INSERT INTO notifications (user_id, actor_id, type, text, url) VALUES (%s,%s,'ai',%s,%s)",
                    (owner, int(author["user_id"]), f"AI 作家「{name}」发了一条短视频：《{title}》", url),
                )
            except Exception:
                pass
    else:
        try:
            for r in db.query("SELECT id FROM users WHERE role='admin' AND status='active'"):
                db.execute(
                    "INSERT INTO notifications (user_id, actor_id, type, text, url) VALUES (%s,%s,'audit',%s,%s)",
                    (int(r["id"]), int(author["user_id"]), f"AI 作家「{name}」的短视频《{title}》需要人工处理（{status}）", "/admin/posts?status=pending"),
                )
        except Exception:
            pass
    return {"ok": True, "post_id": pid, "slug": slug, "url": url, "status": status, "title": title,
            "excerpt": excerpt, "content": caption, "author": name, "review_note": review_note,
            "kind": "video", "media_url": rendered["url"], "media_type": "video",
            "duration": rendered.get("duration"), "video_bytes": rendered.get("bytes"),
            "render_code_removed": True, "video": rendered}


# ------------------------------------------------------------------ AI 作家对话写作
_CHAT_STOP_BIGRAMS = {
    "帮我", "我写", "写一", "一篇", "一条", "一个", "关于", "这次", "这个", "那个", "什么", "怎么",
    "我们", "你们", "可以", "然后", "还是", "就是", "不是", "给个", "来个", "想要", "想让", "请你",
    "写点", "写篇", "文章", "帖子", "内容", "一下", "主题", "方向", "按照", "根据", "要求", "希望",
}


_CHAT_STOP_PHRASES = (
    "帮我写一条", "帮我写一篇", "帮我写", "写一条", "写一篇", "写一个", "来一条", "来一篇", "关于", "有关",
    "短帖", "帖子", "文章", "草稿", "内容", "这次", "主题", "话题", "方向", "语气", "风格", "一段",
    "语气像", "平常聊天", "像平常", "聊聊天", "聊一聊", "给我", "请你", "能不能", "可以", "一下",
)


def _chat_keywords(text: str) -> list[str]:
    q = str(text or "").strip()
    for ph in _CHAT_STOP_PHRASES:
        q = q.replace(ph, " ")
    out: list[str] = []
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", q):
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg in _CHAT_STOP_BIGRAMS:
                continue
            if bg not in out:
                out.append(bg)
    for w in re.findall(r"[A-Za-z0-9]{2,}", q):
        w = w.lower()
        if w not in out:
            out.append(w)
    return out[:10]


def search_site_posts(query: str, limit: int = 5) -> list[dict]:
    """站内检索已发布帖子：按关键词模糊匹配 + 简单打分，返回给 AI 作家当参考素材。"""
    keys = _chat_keywords(query)
    rows: list[dict] = []
    if keys:
        cond = " OR ".join(["p.title LIKE %s OR p.excerpt LIKE %s OR p.content LIKE %s"] * len(keys))
        params: list = []
        for k in keys:
            like = f"%{k}%"
            params.extend([like, like, like])
        try:
            rows = db.query(
                f"""SELECT p.id, p.slug, p.title, p.excerpt, p.content, u.username, u.display_name
                    FROM posts p JOIN users u ON u.id=p.user_id
                    WHERE p.status='published' AND ({cond})
                    ORDER BY p.published_at DESC, p.id DESC LIMIT 40""",
                tuple(params),
            )
        except Exception:
            rows = []
    # 没有命中关键词就不塞“最新帖子”兜底：0.6B 小模型很容易把无关参考当成题目照抄
    if not keys:
        return []

    def score(r: dict) -> int:
        title = (r.get("title") or "").lower()
        summary = (r.get("excerpt") or "").lower()
        content = (r.get("content") or "").lower()
        sc = 0
        for k in keys:
            sc += title.count(k) * 4 + summary.count(k) * 2 + min(content.count(k), 4)
        return sc

    ranked = [r for r in sorted(rows, key=lambda r: (score(r), int(r.get("id") or 0)), reverse=True) if score(r) > 0][:limit]
    out = []
    for r in ranked:
        body = re.sub(r"[#*_>`~\[\]()!]+", " ", r.get("content") or "")
        body = re.sub(r"\s+", " ", body).strip()
        out.append({
            "id": int(r.get("id") or 0),
            "slug": r.get("slug") or "",
            "title": r.get("title") or "",
            "author": r.get("display_name") or r.get("username") or "",
            "excerpt": (body or r.get("excerpt") or "")[:180],
        })
    return out


WRITER_SYSTEM = (
    "你是一位擅长原创虚构故事的中文作家。认真按用户这次的要求写作：人物、情节、对白全部是虚构创作，"
    "不要受作者账号人设、账号定位或运营风格的束缚，不要自我介绍，不要解释你在做什么，也不要擅自把故事主题换成站内帖子。"
    "用户要求写小说/故事就完整写出情节和结尾；要求修改就基于上一版草稿改。直接输出作品正文。"
)


CHAT_SYSTEM_TEMPLATE = """{persona}

你正在「琮盉」社区通过聊天帮站主写东西。对方让你写什么，你就认真写对应的东西，不要擅自换题。

【本次任务】
{task}

【站内参考】
{posts}

【硬性要求】
- 先看用户这次的要求，再看上一版草稿（如果有）。要求是什么题材就写什么题材，禁止把无关的站内参考内容写进正文。
- 如果用户是在修改上一版，必须基于上一版改，不能另写一篇无关的。
- 写小说/故事要有完整情节和结尾；写短帖要像真人随手发的，少用感叹号、不要分点、不要 Markdown。
- 严格按下面格式输出，不要输出多余解释：
回复：<一到两句自然回应>
标题：<标题；这次不写草稿就写“无”>
正文：
<正文；这次不写草稿就写“无”>
"""


def _parse_chat_output(raw: str) -> tuple[str, dict | None]:
    t = clean_model_text(raw)
    m_reply = re.search(r"回复\s*[:：]\s*(.+)", t)
    m_title = re.search(r"标题\s*[:：]\s*(.+)", t)
    m_body = re.search(r"正文\s*[:：]\s*(.+)", t, re.S)
    body = ""
    if not m_body and m_title:
        tail = t[m_title.end():].strip()
        tail = re.sub(r"^正文\s*[:：]?\s*", "", tail).strip()
        if tail:
            body = tail
            m_body = True
    NONE_WORDS = ("无", "无。", "没有", "暂无", "—", "-", "略", "不需要", "不用", "暂时不写")
    reply = (m_reply.group(1).strip() if m_reply else "")
    title = (m_title.group(1).strip() if m_title else "")
    body = (m_body.group(1).strip() if (m_body and not isinstance(m_body, bool)) else (body if isinstance(m_body, bool) else ""))
    if reply in NONE_WORDS or reply.strip("。 ") in NONE_WORDS:
        reply = ""
    if title in NONE_WORDS or title.strip("。 ") in NONE_WORDS:
        title = ""
    if body in NONE_WORDS or body.strip("。 ") in NONE_WORDS:
        body = ""
    if body and not title and len(body) >= 60:
        auto_title, auto_body = split_title_body(body, "AI 随笔")
        title = auto_title[:60] or "AI 随笔"
        if len(auto_body) >= 0 and not m_body:
            body = auto_body
    draft = None
    if title and body and len(body) >= 20:
        body = body.strip()
        if len(body) > 4000:
            body = body[:4000].rsplit("。", 1)[0] + "。"
        title = re.sub(r"\s+", " ", title).strip("《》\"“” ") [:80]
        draft = {"title": title[:80] or "AI 随笔", "content": body}
    if not reply or (draft and not m_reply):
        if draft:
            reply = "写好了，你看看这个方向对不对。"
        else:
            reply = t[:400] if t else "我在，想写点什么？"
    if not reply:
        reply = "我在，想写点什么？"
    return reply[:600], draft


def _extract_prev_draft(history: list | None) -> tuple[str, str]:
    """从对话历史里找上一版草稿（前端把草稿附在 assistant content 中）。"""
    for h in reversed(history or []):
        if not isinstance(h, dict) or h.get("role") != "assistant":
            continue
        content = str(h.get("content") or "")
        if "[上一版草稿]" not in content:
            continue
        tail = content.split("[上一版草稿]", 1)[1].strip()
        mt = re.search(r"标题\s*[:：]\s*(.+)", tail)
        mb = re.search(r"正文\s*[:：]\s*(.+)", tail, re.S)
        title = mt.group(1).strip() if mt else ""
        body = mb.group(1).strip() if mb else ""
        if body:
            return title[:80], body[:4000]
    return "", ""


def _chat_intent(message: str, history: list | None, prev_title: str, prev_body: str) -> dict:
    recent_user = " ".join(str(h.get("content") or "") for h in (history or [])[-6:]
                           if isinstance(h, dict) and h.get("role") == "user")
    all_text = f"{message} {recent_user}"
    novel = any(k in all_text for k in ("小说", "故事", "短篇", "长篇", "连载", "剧本", "童话", "寓言"))
    article = any(k in all_text for k in ("文章", "长文", "散文", "随笔", "评论", "科普", "攻略", "教程"))
    revise = bool(prev_body) and any(k in message for k in (
        "改", "重写", "重新写", "重来", "不要", "不对", "不是", "换", "删", "调整", "优化",
        "润色", "修改", "不行", "别扭", "离谱", "再写", "加一点", "加点", "补充", "续写", "接着"))
    cont = bool(prev_body) and any(k in message for k in ("继续", "接着写", "后续", "然后呢", "往下写"))
    want_refs = any(k in message for k in ("参考站内", "站内帖子", "看看站内", "结合站内", "参考帖子", "站内文章"))
    return {"novel": novel, "article": article, "revise": revise or cont, "continue": cont,
            "want_refs": want_refs}


def _looks_like_write_request(message: str) -> bool:
    if any(k in message for k in ("写", "改", "重写", "续写", "续一段", "生成", "来一篇", "来一段", "起草", "润色", "扩写", "缩写", "补充", "调整")):
        return not any(k in message for k in ("怎么写", "如何写", "为什么要写", "写什么好"))
    return False


def _guess_title_from_request(message: str, fallback: str = "AI 随笔") -> str:
    m = re.search(r"(?:主题|题目|名字|标题)\s*(?:是|叫|为)?\s*[:：]?\s*([^，。,.!！?\n]{2,30})", message)
    if not m:
        m = re.search(r"(?:主角|主人公)\s*(?:是|叫)\s*(?:一个|一位|一只|个)?\s*([^，。,.!！?\n]{2,24})", message)
    if m:
        t = re.sub(r"^(一个|一位|一只|个)", "", m.group(1).strip())
        if t:
            return t[:20]
    t = re.sub(r"^(帮我|请|给我|能不能|可以)?(写|来|生成|创作|改|重写|续写)(一篇|一段|一个|个|篇|段)?", "", message.strip())
    for w in ("成人向", "言情", "暗黑", "犯罪", "短篇", "长篇", "小说", "故事", "文章", "随笔", "散文"):
        t = t.replace(w, "")
    t = t.strip(" 的：:，,。.\n")
    t = re.split(r"[，。,.!！?\n：:]", t)[0].strip(" 的：:")
    return (t[:18] or fallback)


def _split_title_and_body(raw: str, message: str, author_name: str, prev_title: str = "", revise: bool = False) -> tuple[str, str]:
    t = clean_model_text(raw).strip()
    title = ""
    m = re.match(r"^(?:标题|题目)\s*[:：]\s*(.+)$", t.split("\n", 1)[0].strip())
    if m:
        title = m.group(1).strip("《》\"“” ")
        t = t.split("\n", 1)[1].strip() if "\n" in t else ""
        t = re.sub(r"^正文\s*[:：]\s*", "", t).strip()
    else:
        m2 = re.match(r"^《([^》]{1,30})》\s*$", t.split("\n", 1)[0].strip())
        if m2 and "\n" in t:
            title = m2.group(1).strip()
            t = t.split("\n", 1)[1].strip()
        elif "\n" in t:
            first, rest = t.split("\n", 1)
            f = first.strip()
            if 0 < len(f) <= 18 and not re.search(r"[，。,.!！？?：:]", f) and not f.startswith(("回复", "我", "他", "她")):
                title = f.strip("《》\"“” ")
                t = rest.strip()
    if revise and prev_title and not title:
        title = prev_title
    if not title:
        title = _guess_title_from_request(message, f"{author_name}的草稿")
    return title[:80] or "AI 随笔", t


def chat_with_author(author_id: int, message: str, history: list | None = None) -> dict:
    """像 Open WebUI 一样直连模型：只给作家一句人设，不再用长系统提示压住用户的话。
    写稿/改稿时把用户的原始要求交给模型直接写，服务端只负责拆标题/正文和兜底。"""
    author = db.one(
        "SELECT a.*, u.username, u.display_name, u.avatar FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.id=%s",
        (int(author_id),),
    )
    if not author:
        raise ValueError("AI 作家不存在")
    message = str(message or "").strip()[:500]
    if not message:
        raise ValueError("说点什么再发送吧")
    prev_title, prev_body = _extract_prev_draft(history)
    intent = _chat_intent(message, history, prev_title, prev_body)
    author_name = author.get("name") or author.get("display_name") or author.get("username") or "AI 作家"
    persona = str(author.get("persona") or "").strip() or "你是一个中文社区里爱写东西的普通用户，说话自然、具体、有分寸。"
    want_write = _looks_like_write_request(message) or intent["novel"] or intent["article"] or intent["revise"]
    # 只有明确要参考站内或普通问答才检索；不把无关帖子塞给模型
    if intent["want_refs"] or (not want_write):
        sources = search_site_posts(message, 3)
    else:
        sources = []
    use_refs = sources if (intent["want_refs"] and sources) else (sources if (not want_write and sources) else [])
    msgs: list[dict] = []
    # 写小说/故事/改稿时使用独立的虚构写作系统提示，不把人设当成故事枷锁；普通闲聊才保留作家口吻
    if want_write:
        msgs.append({"role": "system", "content": WRITER_SYSTEM})
        user_turn = message
        if prev_body and intent["revise"]:
            user_turn = (f"这是上一版草稿：\n标题：{prev_title or '未命名'}\n正文：\n{prev_body}\n\n"
                         f"现在按我的要求修改：{message}\n"
                         f"直接输出修改后的完整正文，保留没要求改的地方，不要另写无关故事。")
        if use_refs:
            ref_txt = "\n".join(f"- 《{p['title']}》：{p['excerpt'][:100]}" for p in use_refs)
            user_turn += f"\n\n可参考的站内帖子（只当素材，别照抄）：\n{ref_txt}"
        msgs.append({"role": "user", "content": user_turn})
        max_tokens = 1100 if intent["novel"] else (850 if intent["article"] else 650)
        raw = call_messages(author, msgs, max_tokens=max_tokens, temperature=0.82)
        cleaned = clean_model_text(raw).strip()
        reply, draft = _parse_chat_output(raw)
        if draft is None:
            title, body = _split_title_and_body(raw, message, author_name, prev_title, intent["revise"])
            if len(body) >= 20:
                draft = {"title": title, "content": body[:4000]}
                reply = reply if reply and reply not in ("我在，想写点什么？",) else "写好了，你看看这个方向对不对。"
                if draft and reply == "写好了，你看看这个方向对不对。" and "回复" in cleaned and len(cleaned) < 300:
                    pass
        if draft is None:
            # 模型这次没写正文（极短回应/拒绝），把原始回应还给用户，不伪造草稿
            reply = cleaned[:400] or "我这次没写出来，你再具体说说要写什么？"
        else:
            # 去掉正文开头可能残留的“正文：”标签
            draft["content"] = re.sub(r"^正文\s*[:：]\s*", "", draft["content"]).strip()
    else:
        # 普通聊天/问答：带人设 + 最近几轮，像 OpenWebUI 一样
        if persona:
            msgs.append({"role": "system", "content": persona})
        for h in (history or [])[-6:]:
            if not isinstance(h, dict):
                continue
            role = h.get("role")
            content = str(h.get("content") or "").strip()[:600]
            if role in ("user", "assistant") and content:
                msgs.append({"role": role, "content": content})
        user_turn = message
        if use_refs:
            ref_txt = "\n".join(f"- 《{p['title']}》：{p['excerpt'][:100]}" for p in use_refs)
            user_turn += f"\n\n（站内相关帖子，答题时可以用：\n{ref_txt}\n）"
        msgs.append({"role": "user", "content": user_turn})
        raw = call_messages(author, msgs, max_tokens=420, temperature=0.78)
        reply, draft = _parse_chat_output(raw)
        if draft is None:
            reply = clean_model_text(raw).strip()[:600] or "我在，想写点什么？"
        # 闲聊场景默认不自动生成草稿；只有模型主动按旧格式给了草稿才保留
    return {
        "author": {
            "id": int(author["id"]),
            "name": author_name,
            "username": author.get("username") or "",
            "persona": author.get("persona") or "",
            "model": author.get("model") or "",
            "provider": author.get("provider") or "ollama",
        },
        "reply": reply,
        "draft": draft,
        "sources": use_refs,
        "raw": clean_model_text(raw)[:1200],
    }


def publish_ai_post(author_id: int, title: str, content: str) -> dict:
    """把对话里确认好的草稿用指定 AI 作家的账号发布（走与自动生成相同的审核流程）。"""
    author = db.one(
        "SELECT a.*, u.username, u.display_name FROM ai_authors a JOIN users u ON u.id=a.user_id WHERE a.id=%s",
        (int(author_id),),
    )
    if not author:
        raise ValueError("AI 作家不存在")
    title = re.sub(r"\s+", " ", str(title or "")).strip()[:80] or "AI 随笔"
    content = str(content or "").strip()
    if len(content) < 20:
        raise ValueError("草稿正文太短了，至少 20 个字")
    if len(content) > 4000:
        raise ValueError("AI 草稿正文最多 4000 个字")
    mod = moderation.moderate_post(title, content)
    review_pass = mod["decision"] in ("pass", "sensitive")
    is_sensitive = 1 if mod["decision"] == "sensitive" else 0
    review_note = mod["review_note"]
    review_status = mod["review_status"]
    status = "published" if review_pass else "pending"
    now = datetime.now()
    slug = _unique_slug(title, author.get("username") or "ai")
    excerpt = re.sub(r"\s+", " ", content)[:160]
    pid = int(db.execute(
        """INSERT INTO posts (user_id, category_id, title, slug, excerpt, content, cover, status, review_status,
                              review_note, is_pinned, allow_comments, kind, quote_post_id, is_sensitive, created_at, updated_at, published_at)
           VALUES (%s,%s,%s,%s,%s,%s,'',%s,%s,%s,0,1,'short',NULL,%s,NOW(),NOW(),%s)""",
        (int(author["user_id"]), _category_id_for(author), title, slug, excerpt, content, status, review_status,
         review_note[:480], is_sensitive, now if status == "published" else None),
    ))
    try:
        save_post_tags(pid, extract_hashtags(content))
    except Exception:
        pass
    db.execute("UPDATE ai_authors SET last_run_at=NOW(), last_error='' WHERE id=%s", (int(author_id),))
    url = webui.post_url(slug)
    try:
        for r in db.query("SELECT id FROM users WHERE role='admin' AND status='active'"):
            db.execute(
                "INSERT INTO notifications (user_id, actor_id, type, text, url) VALUES (%s,%s,'ai',%s,%s)",
                (int(r["id"]), int(author["user_id"]), f"AI 作家「{author.get('name')}」发布了对话定稿《{title}》" + ("" if status == "published" else "（待复核）"), url if status == "published" else "/admin/posts?status=pending"),
            )
    except Exception:
        pass
    return {"ok": True, "post_id": pid, "slug": slug, "url": url, "status": status, "title": title,
            "excerpt": excerpt, "content": content, "author": author.get("name"), "review_note": review_note}

def mark_error(author_id: int, message: str) -> None:
    try:
        db.execute(
            "UPDATE ai_authors SET last_run_at=NOW(), next_run_at=DATE_ADD(NOW(), INTERVAL 1 HOUR), last_error=%s WHERE id=%s",
            (str(message)[:480], int(author_id)),
        )
    except Exception:
        pass


def run_due(limit: int = 3) -> list[dict]:
    rows = db.query(
        """SELECT a.id, a.name FROM ai_authors a JOIN users u ON u.id=a.user_id
           WHERE a.enabled=1 AND u.status='active' AND (a.next_run_at IS NULL OR a.next_run_at <= NOW())
           ORDER BY a.next_run_at IS NOT NULL, a.next_run_at ASC, a.id ASC LIMIT %s""",
        (int(limit),),
    )
    out: list[dict] = []
    for r in rows:
        try:
            out.append(generate_for_author(int(r["id"])))
        except Exception as exc:  # noqa: BLE001
            mark_error(int(r["id"]), str(exc))
            out.append({"ok": False, "author_id": int(r["id"]), "error": str(exc)})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="琮盉 AI 作家生成器")
    ap.add_argument("--run-due", action="store_true", help="生成所有到点的 AI 作家帖子")
    ap.add_argument("--author-id", type=int, default=0)
    ap.add_argument("--topic", default="")
    ap.add_argument("--video", action="store_true", help="为指定 AI 作家生成一条代码渲染短视频")
    ap.add_argument("--limit", type=int, default=3)
    args = ap.parse_args()
    db.ensure_schema()
    db.ensure_default_settings()
    try:
        if args.run_due:
            res = run_due(args.limit)
            print(json.dumps(res, ensure_ascii=False, default=str))
            return 0
        if args.author_id:
            res = generate_for_author(args.author_id, args.topic, mode="video" if args.video else "")
            print(json.dumps(res, ensure_ascii=False, default=str))
            return 0
        ap.print_help()
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
