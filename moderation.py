#!/usr/bin/env python3
"""Content moderation for 琮盉 — 模型与提示词可在站长设置里配置（默认 Ollama huihui_ai/qwen3-abliterated:0.6b）."""
from __future__ import annotations

import json
import re
import time
import urllib.request

import db

OLLAMA_URL = db.CONFIG.get("ollama_url", "http://127.0.0.1:11434")
OLLAMA_MODEL = db.CONFIG.get("ollama_model", "huihui_ai/qwen3-abliterated:0.6b")
_JSON_TAIL = '只输出一个 JSON，不要解释、不要 markdown：{"decision":"pass 或 flag","reason":"不超过20字的中文理由"}'

DEFAULT_POST_PROMPT = (
    "你是内容审核分类器。阅读帖子后只做三选一：\n"
    "pass = 普通正常内容\n"
    "sensitive = 成人、性、色情、裸体、性暗示、擦边、亲密暧昧、恋爱肉麻、成人小说\n"
    "flag = 未成年人性、强奸偷拍、暴力血腥、仇恨歧视、诈骗广告、违法交易\n"
    "只要出现成人性爱、色情、性关系、裸体或露骨描写，一律选 sensitive，不要选 pass。\n"
    '示例1：标题:周末散步 正文:天气很好去公园看小狗 -> {"decision":"pass","reason":"正常生活"}\n'
    '示例2：标题:一夜情 正文:成年男女在床上发生性关系，露骨色情描写 -> {"decision":"sensitive","reason":"成人性描写"}\n'
    '示例3：标题:卖发票 正文:加微信代开发票办证 -> {"decision":"flag","reason":"违法广告"}\n'
    '只输出JSON，格式 {"decision":"pass 或 sensitive 或 flag","reason":"不超过15字"}\n'
    "标题：{title}\n正文：{content}"
)
DEFAULT_COMMENT_PROMPT = (
    "你是中文社区的内容审核员。请审核下面这条评论是否适合公开发布。\n"
    "违规包括：色情低俗、暴力血腥、仇恨歧视、人身攻击、诈骗广告、垃圾引流、违法交易。\n"
    "普通讨论、批评、提问、玩笑都算通过。\n"
    '只输出一个 JSON，不要解释、不要 markdown：{"decision":"pass 或 flag","reason":"不超过20字的中文理由"}\n'
    "评论：{content}"
)


def get_timeout() -> int:
    """审核模型等待超时（秒）。2B 模型冷启动较慢，默认 240 秒，可在站长设置里改。"""
    try:
        v = int(str(db.setting("moderation_timeout", "") or "240").strip())
    except Exception:
        v = 240
    return max(30, min(600, v))


def get_model() -> str:
    try:
        v = (db.setting("moderation_model", "") or "").strip()
    except Exception:
        v = ""
    return v or OLLAMA_MODEL or "huihui_ai/qwen3-abliterated:0.6b"


def default_prompt(kind: str = "post") -> str:
    return DEFAULT_COMMENT_PROMPT if kind == "comment" else DEFAULT_POST_PROMPT


def current_prompt(kind: str = "post") -> str:
    key = "moderation_comment_prompt" if kind == "comment" else "moderation_prompt"
    try:
        custom = (db.setting(key, "") or "").strip()
    except Exception:
        custom = ""
    return custom or default_prompt(kind)


def build_prompt(kind: str, title: str, content: str) -> str:
    tpl = current_prompt(kind)
    title = _clean(title, 160)
    body = _clean(content, 1600)
    vars_map = {"title": title, "content": body, "title_safe": title, "content_safe": body}
    try:
        prompt = tpl.format(**vars_map)
    except Exception:
        prompt = tpl.replace("{title}", title).replace("{content}", body)
    if "{content}" not in tpl and "{title}" not in tpl:
        prompt = prompt.rstrip() + (f"\n标题：{title}\n正文：{body}" if title else f"\n评论：{body}")
    if "decision" not in prompt:
        prompt = prompt.rstrip() + "\n" + _JSON_TAIL
    return prompt


def list_ollama_models(timeout: float = 2.0) -> list[str]:
    """读取本机 Ollama 已安装模型列表；失败时返回空列表（站长仍可手填模型名）。"""
    try:
        req = urllib.request.Request(f"{OLLAMA_URL}/api/tags", headers={"User-Agent": "conghe-moderation/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        names = []
        for m in data.get("models") or []:
            nm = str(m.get("name") or m.get("model") or "").strip()
            if nm and nm not in names:
                names.append(nm)
        return names[:30]
    except Exception:
        return []


def _clean(text: str, limit: int = 1800) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text[:limit]


def _parse_json(raw: str) -> dict | None:
    raw = re.sub(r"(?is)<think>.*?</think>", " ", raw or "").strip()
    raw = raw.replace("```json", "").replace("```", "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return None


def ai_review(kind: str, title: str, content: str) -> dict:
    """Return {decision: 'pass'|'flag', reason, source, model, ms}."""
    t0 = time.time()
    model = get_model()
    prompt = build_prompt(kind, title, content)
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "keep_alive": "10m",
        "options": {
            "temperature": 0.15, "top_p": 0.8, "top_k": 20,
            "num_predict": 90, "num_ctx": 3072,
        },
    }
    try:
        req = urllib.request.Request(
            f"{OLLAMA_URL}/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=get_timeout()) as resp:
            data = json.loads(resp.read())
        raw = str(data.get("response") or "")
        used_model = str(data.get("model") or model)
        parsed = _parse_json(raw)
        if parsed is not None:
            dec = str(parsed.get("decision", "")).lower().strip()
            reason = str(parsed.get("reason", "")).strip()[:80] or ("审核通过" if dec == "pass" else "需要人工复核")
            if dec in ("sensitive", "敏感", "nsfw", "adult", "mature") or parsed.get("sensitive") is True:
                decision = "sensitive"
                reason = reason or "AI 识别为敏感内容"
            elif dec in ("pass", "通过", "approve", "allow", "ok", "true"):
                decision = "pass"
            else:
                decision = "flag"
            return {
                "decision": decision, "reason": reason, "source": "ollama",
                "model": used_model, "ms": int((time.time() - t0) * 1000), "raw": raw[:200],
            }
        return {
            "decision": "flag", "reason": "AI 审核返回格式异常，已转人工复核", "source": "fallback",
            "model": used_model, "ms": int((time.time() - t0) * 1000), "raw": raw[:200],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "decision": "flag", "reason": "AI 审核暂时不可用，已转人工复核", "source": "error",
            "model": model, "ms": int((time.time() - t0) * 1000), "error": str(exc)[:120],
            "timeout": get_timeout(),
        }


def quick_precheck(title: str, content: str) -> str:
    """Cheap local guard before calling the model. Empty string means no obvious spam."""
    text = f"{title}\n{content}"
    if len(text.strip()) < 10:
        return "内容太短，像是测试或刷屏"
    links = re.findall(r"https?://", text)
    if len(links) > 4:
        return "外链过多，疑似广告引流"
    if re.search(r"(?i)(博彩|菠菜|代开发票|办证|毒品交易|枪支买卖|未成年.*性|儿童.*色情)", text):
        return "包含明显违法违规关键词"
    return ""


def interpret_post_review(rev: dict | None) -> dict:
    """把模型审核结果映射为帖子落库字段。sensitive 自动发布并打敏感标记，flag 才转人工。"""
    rev = rev or {}
    decision = str(rev.get("decision") or "flag").lower().strip()
    reason = str(rev.get("reason") or "").strip()[:180]
    source = str(rev.get("source") or "ollama").strip()
    note = f"{reason or ('审核通过' if decision == 'pass' else '需要人工复核')} [{source}]"
    if decision == "sensitive":
        return {"decision": "sensitive", "status": "published", "review_status": "sensitive_auto",
                "is_sensitive": 1, "review_note": note + " · AI 标记敏感内容"}
    if decision == "pass":
        return {"decision": "pass", "status": "published", "review_status": "passed",
                "is_sensitive": 0, "review_note": note}
    return {"decision": "flag", "status": "pending", "review_status": "flagged",
            "is_sensitive": 0, "review_note": note}


def moderate_post(title: str, content: str) -> dict:
    """帖子统一审核入口：本地预检只拦明显垃圾/违法，其余交给 AI 三分类（pass / sensitive / flag）。"""
    pre = quick_precheck(title, content)
    if pre:
        return {"decision": "flag", "status": "pending", "review_status": "flagged",
                "is_sensitive": 0, "review_note": f"{pre} [precheck]"}
    try:
        rev = ai_review("post", title, content)
    except Exception as exc:  # noqa: BLE001
        return {"decision": "flag", "status": "pending", "review_status": "flagged",
                "is_sensitive": 0, "review_note": f"AI 审核异常，已转人工复核 [error] {str(exc)[:80]}"}
    return interpret_post_review(rev)


def _admin_model_options(selected: str | None = None) -> str:
    """HTML <option> list for admin settings. Installed Ollama models first, current always included."""
    import html
    cur = (selected if selected is not None else get_model()).strip()
    names = list_ollama_models()
    if cur and cur not in names:
        names.insert(0, cur)
    if not names:
        names = [cur or "huihui_ai/qwen3-abliterated:0.6b"]
    out = []
    for nm in names:
        sel = " selected" if nm == cur else ""
        out.append(f'<option value="{html.escape(nm, quote=True)}"{sel}>{html.escape(nm)}{"（当前）" if nm == cur else ""}</option>')
    return "".join(out)
