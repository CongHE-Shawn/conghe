#!/usr/bin/env python3
"""AI 作家短视频（v1.7 插画版）：AI 写分镜脚本 → 生成本次专属 Python + PyCairo 插画渲染代码 →
逐帧绘制扁平卡通小剧场（橘猫「橘团」& 小狗「年糕」+ 场景/道具/表情/对话气泡/惯性动作）→ ffmpeg 合成 MP4。
渲染结束后立即删除临时渲染脚本、滤镜与中间缓存，只保留最终 MP4。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
MEDIA_DIR = BASE_DIR / "uploads" / "media"
TMP_PREFIX = "conghe-ai-video-"
MAX_BYTES = 900 * 1024
WIDTH, HEIGHT, FPS = 540, 960, 15
MAX_SCENES = 6
DEFAULT_FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"

SCENES = ("bedroom", "living", "door", "kitchen", "desk", "park", "night")
PROPS = ("bed", "sofa", "tree", "shoes", "slipper", "blanket", "desk", "bowl", "toolbox", "toy", "none")
CASTS = ("lead", "helper", "both")
ACTIONS = ("sit", "knead", "wag", "peek", "shock", "proud")
MOODS = ("tech", "fresh", "warm", "night", "pink", "calm", "culture")


def cleanup_stale(older_than: int = 3600) -> int:
    """清理异常退出留下的临时目录/脚本缓存（只动自己的 conghé-ai-video-*）。"""
    n = 0
    root = Path(tempfile.gettempdir())
    now = time.time()
    try:
        for p in root.glob(TMP_PREFIX + "*"):
            try:
                if now - p.stat().st_mtime > older_than:
                    shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
                    n += 1
            except OSError:
                pass
    except OSError:
        pass
    return n


def _clean_text(s: str, limit: int) -> str:
    t = re.sub(r"[\r\n\t]+", " ", str(s or ""))
    t = re.sub(r"\s{2,}", " ", t).strip(" \"'“”‘’《》")
    return t[:limit].strip()


def _clean_bubble(s: str, limit: int = 16) -> str:
    """0.6B 小模型常把气泡写成「旁白，'未说完的半句」，这里收成干净的一句。"""
    t = re.sub(r"[\r\n\t]+", " ", str(s or ""))
    t = re.sub(r"\s{2,}", " ", t).strip(" \"'“”‘’《》")
    m = re.search(r"[，,]\s*['‘“\"]\s*(.+)$", t)
    if m:
        t = m.group(1).strip(" \"'“”‘’")
    t = t.replace("'", "").replace('"', "")
    t = re.sub(r"[\.。·…]+$", "", t).strip()
    clipped = bool(m) or len(t) > limit
    if len(t) > limit:
        cut = t[:limit]
        # 优先在标点处收住，避免半句话被硬切
        pos = max(cut.rfind(c) for c in "，。！？～!?")
        t = cut[:pos + 1] if pos >= max(4, limit - 8) else cut
    t = t.strip("，,、 ")
    if clipped and t and t[-1] not in "。！？～!?…—":
        t += "…"
    return t[:limit + 1]


def _infer_fx(text: str) -> str:
    if any(k in text for k in ("雨", "淋", "滴", "伞", "雷")):
        return "rain"
    if any(k in text for k in ("雪", "下雪", "雪花")):
        return "snow"
    return ""


def _infer_speaker(bubble: str, cast: str, idx: int = 0) -> str:
    b = str(bubble or "")
    if cast == "helper":
        return "helper"
    if cast == "lead":
        return "lead"
    if any(k in b for k in ("汪", "狗", "年糕")) or (idx % 2 == 1):
        return "helper"
    return "lead"


def _unique_bubble(bubble: str, used: set, cast: str, action: str, idx: int) -> str:
    b = str(bubble or "").strip()
    if b and b not in used:
        used.add(b)
        return b
    cand = _default_bubble(cast, action, idx)
    if cand in used:
        cand = cand.rstrip("～!！？?") + "呀"
    used.add(cand)
    return cand


def _infer_scene(text: str) -> str:
    if any(k in text for k in ("圣诞", "礼物", "树", "装饰")):
        return "living"
    if any(k in text for k in ("床", "睡", "踩奶", "被子", "枕头", "早安", "起床")):
        return "bedroom"
    if any(k in text for k in ("门", "鞋", "上班", "出门", "回家", "门口", "玄关", "快递")):
        return "door"
    if any(k in text for k in ("饭", "吃", "碗", "厨房", "早餐", "煎蛋", "猫粮", "狗粮", "饿")):
        return "kitchen"
    if any(k in text for k in ("电脑", "工作", "账", "会员", "代码", "NAS", "写", "桌", "加班", "文件", "学习")):
        return "desk"
    if any(k in text for k in ("风", "公园", "街", "太阳", "散步", "楼下", "外面", "草", "树荫")):
        return "park"
    if any(k in text for k in ("夜", "月亮", "星", "晚上", "晚安", "灯")):
        return "night"
    return "living"


def _infer_prop(scene: str, text: str) -> str:
    if any(k in text for k in ("修", "工具", "师傅", "修理", "工具箱")):
        return "toolbox"
    if any(k in text for k in ("圣诞", "礼物", "树")):
        return "tree"
    if any(k in text for k in ("鞋", "上班", "出门", "门口")):
        return "shoes"
    if any(k in text for k in ("床", "睡", "踩奶", "被子", "枕头")):
        return "bed"
    if any(k in text for k in ("饭", "吃", "碗", "猫粮", "狗粮", "饿")):
        return "bowl"
    if any(k in text for k in ("电脑", "工作", "账", "会员", "桌", "代码", "NAS")):
        return "desk"
    if any(k in text for k in ("沙发", "电视", "电影", "窝")):
        return "sofa"
    if any(k in text for k in ("逗猫棒", "玩具", "球")):
        return "toy"
    return {"bedroom": "bed", "living": "sofa", "door": "shoes", "kitchen": "bowl",
            "desk": "desk", "park": "none", "night": "sofa"}.get(scene, "none")


def _infer_cast(text: str, idx: int = 0) -> str:
    has_cat = any(k in text for k in ("猫", "橘团", "踩奶", "喵"))
    has_dog = any(k in text for k in ("狗", "年糕", "汪"))
    if has_cat and has_dog:
        return "both"
    if has_dog:
        return "helper"
    if has_cat:
        return "lead"
    return "lead" if idx % 2 == 0 else "both"


def _infer_action(text: str, scene: str, prop: str) -> str:
    if any(k in text for k in ("踩", "踏", "揉", "床是踩软")):
        return "knead"
    if any(k in text for k in ("惊", "吓", "诶", "突然", "以为", "竟然", "居然")):
        return "shock"
    if any(k in text for k in ("偷看", "观察", "盯", "探头", "看")):
        return "peek"
    if any(k in text for k in ("得意", "骄傲", "哼哼", "厉害", "归我")):
        return "proud"
    if any(k in text for k in ("摇", "跑", "开心", "哈哈", "喜欢", "玩", "上班")):
        return "wag"
    if prop == "bed":
        return "knead"
    return "sit"


def _default_bubble(cast: str, action: str, idx: int) -> str:
    if action == "knead":
        return "踩踩踩～"
    if action == "shock":
        return "诶？！"
    if action == "peek":
        return "偷偷看一眼"
    if action == "proud":
        return "哼哼～"
    if action == "wag":
        return "嘿嘿～"
    return ["让我看看", "今天也开心", "原来如此"][idx % 3] if cast != "helper" else ["让我想想", "有点意思", "先记下来"][idx % 3]


def normalize_spec(raw: dict | None, author_name: str = "AI 作家", fallback_title: str = "", fallback_caption: str = "") -> dict:
    raw = raw if isinstance(raw, dict) else {}
    style = raw.get("style") if isinstance(raw.get("style"), dict) else {}
    title = _clean_text(raw.get("title") or fallback_title or f"{author_name}的小剧场", 36)
    caption = _clean_text(raw.get("caption") or fallback_caption or title, 300)
    mood_raw = str(raw.get("mood") or "").strip().lower()
    mood = mood_raw if mood_raw in MOODS else ("fresh" if "fresh" in mood_raw else "warm")
    series = _clean_text(raw.get("series") or style.get("series") or f"{author_name}的小剧场", 24)
    scenes_in = raw.get("scenes") if isinstance(raw.get("scenes"), list) else []
    scenes: list[dict] = []
    used_bubbles: set[str] = set()
    for i, it in enumerate(scenes_in[:MAX_SCENES]):
        if isinstance(it, str):
            it = {"text": it}
        if not isinstance(it, dict):
            continue
        text = _clean_text(it.get("text") or it.get("headline") or "", 20)
        sub = _clean_text(it.get("sub") or "", 32)
        bubble = _clean_bubble(it.get("bubble") or "", 16)
        if not text and not sub:
            continue
        combo = f"{title} {caption} {text} {sub} {bubble}"
        scene = str(it.get("scene") or it.get("bg") or "").strip().lower()
        if scene not in SCENES:
            scene = _infer_scene(combo)
        prop = str(it.get("prop") or "").strip().lower()
        if prop not in PROPS:
            prop = _infer_prop(scene, combo)
        cast = str(it.get("cast") or "").strip().lower()
        cast = {"cat": "lead", "dog": "helper", "primary": "lead", "secondary": "helper"}.get(cast, cast)
        if cast not in CASTS:
            cast = _infer_cast(combo, len(scenes))
        action = str(it.get("action") or "").strip().lower()
        if action not in ACTIONS:
            action = _infer_action(combo, scene, prop)
        if not bubble:
            bubble = _clean_bubble(it.get("dialogue") or "", 16) or _default_bubble(cast, action, len(scenes))
        bubble = _unique_bubble(bubble, used_bubbles, cast, action, len(scenes))
        if "fx" in it:
            fx = str(it.get("fx") or "").strip().lower()
            if fx not in ("rain", "snow"):
                fx = ""
        else:
            fx = _infer_fx(f"{text} {sub} {bubble}") or ""
            if not fx and scene in ("park", "living", "door"):
                fx = _infer_fx(title)
        speaker = str(it.get("speaker") or "").strip().lower()
        speaker = {"cat": "lead", "dog": "helper"}.get(speaker, speaker)
        if speaker not in ("lead", "helper") or (cast == "lead" and speaker == "helper") or (cast == "helper" and speaker == "lead"):
            speaker = _infer_speaker(bubble, cast, len(scenes))
        try:
            dur = float(it.get("duration") or 3.5)
        except Exception:
            dur = 3.5
        dur = max(3.0, min(4.5, dur))
        wet = bool(it.get("wet")) or any(k in f"{text} {sub}" for k in ("落汤", "湿透", "淋湿", "淋成", "湿漉漉"))
        scenes.append({"text": text or sub, "sub": sub, "bubble": bubble, "scene": scene, "prop": prop,
                       "cast": cast, "action": action, "speaker": speaker, "fx": fx, "wet": wet, "duration": dur})
    if len(scenes) < 2:
        # 从配文/标题里切句子兜底，保证 3–4 个分镜，自动匹配场景与角色
        parts = [p.strip() for p in re.split(r"[。！？!?\n；;]+", caption or title) if p.strip()]
        if not parts:
            parts = ["先别急着下结论", "事情好像有点不对", "原来是这样"]
        while len(parts) < 3:
            parts.append(["把这一刻记下来", "小剧场下一集见", "今天也有新发现"][len(parts) % 3])
        scenes = []
        for i, p in enumerate(parts[:4]):
            text = _clean_text(p, 15)
            combo = f"{title} {p}"
            scene = _infer_scene(combo)
            prop = _infer_prop(scene, combo)
            cast = _infer_cast(combo, i)
            action = _infer_action(combo, scene, prop)
            scenes.append({"text": text, "sub": _clean_text(title, 20) if i == 0 else "",
                           "bubble": _unique_bubble(_default_bubble(cast, action, i), used_bubbles, cast, action, i),
                           "scene": scene, "prop": prop, "cast": cast, "action": action,
                           "speaker": _infer_speaker("", cast, i), "fx": _infer_fx(combo), "wet": False, "duration": 3.4})
    while len(scenes) < 3:
        prev = scenes[-1]
        scenes.append({"text": "把这一刻记下来", "sub": title,
                       "bubble": _unique_bubble("……", used_bubbles, prev["cast"], "sit", len(scenes)),
                       "scene": prev["scene"], "prop": prev["prop"], "cast": prev["cast"], "action": "sit",
                       "speaker": _infer_speaker("……", prev["cast"], len(scenes)),
                       "fx": prev.get("fx") or "", "wet": False, "duration": 3.2})
    total = sum(float(x["duration"]) for x in scenes)
    if total > 24.0:
        scale = 24.0 / total
        for x in scenes:
            x["duration"] = max(2.8, round(float(x["duration"]) * scale, 2))
    return {"title": title, "caption": caption, "mood": mood, "author": _clean_text(author_name, 20),
            "series": series, "style": style, "scenes": scenes}


# ====================================================================== 每次生成的专属渲染代码
# 运行环境：/usr/bin/python3 + pycairo + ffmpeg。此脚本只写入临时目录，渲染结束立即删除。
_CARTOON_JOB = r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# 本次 AI 短视频专属插画渲染代码（临时文件，渲染结束立即删除）
import json, math, os, shutil, subprocess, sys, time
from pathlib import Path
import cairo

SPEC = __SPEC__
CRF = __CRF__
W, H, FPS = 540, 960, 15
OUT = Path(sys.argv[1]).resolve()
WORK = Path(__file__).resolve().parent

FONT = "Noto Sans CJK SC"
STYLE = SPEC.get("style") if isinstance(SPEC.get("style"), dict) else {}

def _rgb(v, fallback):
    try:
        return (float(v[0]), float(v[1]), float(v[2]))
    except Exception:
        return fallback

INK = _rgb(STYLE.get("ink"), (0.285, 0.165, 0.090))          # 深色描边（随作家风格变化）
INK_SOFT = (INK[0] + 0.12, INK[1] + 0.10, INK[2] + 0.08)
CREAM = _rgb(STYLE.get("paper"), (1.0, 0.965, 0.88))
YELLOW = _rgb(STYLE.get("highlight"), (1.0, 0.86, 0.36))
ORANGE = (0.957, 0.620, 0.267)
ORANGE_D = (0.80, 0.42, 0.14)
DOG_BODY = (0.98, 0.87, 0.68)
DOG_EAR = (0.76, 0.52, 0.32)
PINK = (0.96, 0.66, 0.69)
WHITE = (1.0, 0.99, 0.97)
RED = (0.92, 0.34, 0.34)
GREEN = (0.33, 0.64, 0.42)
TAU = (0.90, 0.72, 0.47)
LEAD_CHAR = STYLE.get("lead") if isinstance(STYLE.get("lead"), dict) else {"kind": "cat", "name": "橘团"}
HELPER_CHAR = STYLE.get("helper") if isinstance(STYLE.get("helper"), dict) else {"kind": "dog", "name": "年糕"}
FORMAT = STYLE.get("format") or "pet_duo"

# ---------------------------------------------------------------- basic paint helpers
def C(rgb, a=1.0):
    return (rgb[0], rgb[1], rgb[2], a)

def src(ctx, rgb, a=1.0):
    ctx.set_source_rgba(rgb[0], rgb[1], rgb[2], a)

def ell_path(ctx, cx, cy, rx, ry, rot=0.0):
    ctx.save()
    ctx.translate(cx, cy)
    if rot:
        ctx.rotate(rot)
    ctx.scale(max(rx, 0.01), max(ry, 0.01))
    ctx.arc(0, 0, 1, 0, math.tau)
    ctx.restore()

def ell(ctx, cx, cy, rx, ry, fill=None, stroke=INK, lw=8, rot=0.0, alpha=1.0):
    ell_path(ctx, cx, cy, rx, ry, rot)
    if fill is not None:
        src(ctx, fill, alpha)
        if stroke is not None and lw > 0:
            ctx.fill_preserve()
        else:
            ctx.fill()
    if stroke is not None and lw > 0:
        src(ctx, stroke, alpha)
        ctx.set_line_width(lw)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.stroke()

def rrect_path(ctx, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    ctx.close_path()

def rrect(ctx, x, y, w, h, r, fill=None, stroke=INK, lw=8, alpha=1.0):
    rrect_path(ctx, x, y, w, h, r)
    if fill is not None:
        src(ctx, fill, alpha)
        if stroke is not None and lw > 0:
            ctx.fill_preserve()
        else:
            ctx.fill()
    if stroke is not None and lw > 0:
        src(ctx, stroke, alpha)
        ctx.set_line_width(lw)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.stroke()

def poly(ctx, pts, fill=None, stroke=INK, lw=8, alpha=1.0, close=True):
    ctx.new_path()
    ctx.move_to(*pts[0])
    for p in pts[1:]:
        ctx.line_to(*p)
    if close:
        ctx.close_path()
    if fill is not None:
        src(ctx, fill, alpha)
        if stroke is not None and lw > 0:
            ctx.fill_preserve()
        else:
            ctx.fill()
    if stroke is not None and lw > 0:
        src(ctx, stroke, alpha)
        ctx.set_line_width(lw)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.stroke()

def stroke_line(ctx, pts, rgb, lw=8, alpha=1.0):
    ctx.new_path()
    ctx.move_to(*pts[0])
    for p in pts[1:]:
        ctx.line_to(*p)
    src(ctx, rgb, alpha)
    ctx.set_line_width(lw)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.stroke()

def curve(ctx, pts, rgb, lw=10, alpha=1.0, outline=None, outline_lw=0):
    # cubic bezier: [p0, c1, c2, p1]
    if outline is not None and outline_lw > 0:
        ctx.new_path(); ctx.move_to(*pts[0]); ctx.curve_to(*pts[1], *pts[2], *pts[3])
        src(ctx, outline, alpha); ctx.set_line_width(lw + outline_lw); ctx.set_line_cap(cairo.LINE_CAP_ROUND); ctx.stroke()
    ctx.new_path(); ctx.move_to(*pts[0]); ctx.curve_to(*pts[1], *pts[2], *pts[3])
    src(ctx, rgb, alpha); ctx.set_line_width(lw); ctx.set_line_cap(cairo.LINE_CAP_ROUND); ctx.stroke()

def star(ctx, cx, cy, r, fill=YELLOW, stroke=INK, lw=4, rot=0.0):
    pts = []
    for i in range(10):
        ang = -math.pi / 2 + rot + i * math.pi / 5
        rr = r if i % 2 == 0 else r * 0.45
        pts.append((cx + math.cos(ang) * rr, cy + math.sin(ang) * rr))
    poly(ctx, pts, fill=fill, stroke=stroke, lw=lw)

def heart(ctx, cx, cy, r, fill=PINK, stroke=INK, lw=4, alpha=1.0):
    ctx.save(); ctx.translate(cx, cy); ctx.scale(r / 20.0, r / 20.0)
    ctx.new_path()
    ctx.move_to(0, 17)
    ctx.curve_to(-26, 0, -22, -20, -10, -20)
    ctx.curve_to(-3, -20, 0, -13, 0, -10)
    ctx.curve_to(0, -13, 3, -20, 10, -20)
    ctx.curve_to(22, -20, 26, 0, 0, 17)
    ctx.close_path(); ctx.restore()
    src(ctx, fill, alpha); ctx.fill_preserve(); src(ctx, stroke, alpha); ctx.set_line_width(lw); ctx.stroke()

def paw(ctx, cx, cy, r, color=INK, alpha=0.9):
    ell(ctx, cx, cy, r, r * 0.82, fill=color, stroke=None, lw=0, alpha=alpha)
    for dx, dy in [(-0.9, -0.9), (-0.32, -1.25), (0.32, -1.25), (0.9, -0.9)]:
        ell(ctx, cx + dx * r, cy + dy * r * 0.72, r * 0.28, r * 0.34, fill=color, stroke=None, lw=0, alpha=alpha)

# ---------------------------------------------------------------- text helpers
def set_font(ctx, size, bold=True):
    ctx.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)

def text_ext(ctx, text, size, bold=True):
    set_font(ctx, size, bold)
    return ctx.text_extents(text)

def draw_text(ctx, text, cx, y, size, fill=CREAM, stroke=INK, lw=10, bold=True, alpha=1.0, align="center", rotate=0.0):
    if not text:
        return
    ext = text_ext(ctx, text, size, bold)
    x = cx - ext.width / 2 - ext.x_bearing if align == "center" else (cx - ext.x_bearing if align == "left" else cx - ext.width - ext.x_bearing)
    ctx.save()
    if rotate:
        ctx.translate(cx, y); ctx.rotate(rotate); ctx.translate(-cx, -y)
    set_font(ctx, size, bold)
    ctx.move_to(x, y)
    ctx.text_path(text)
    if stroke is not None and lw > 0:
        src(ctx, stroke, alpha); ctx.set_line_width(lw); ctx.set_line_join(cairo.LINE_JOIN_ROUND); ctx.stroke_preserve()
    src(ctx, fill, alpha); ctx.fill()
    ctx.restore()

def wrap_cjk(text, max_chars, max_lines=3):
    text = str(text or "").strip()
    if not text:
        return []
    lines, cur = [], ""
    for ch in text:
        if len(cur) >= max_chars:
            lines.append(cur); cur = ""
        cur += ch
    if cur:
        lines.append(cur)
    return lines[:max_lines]

def draw_multiline(ctx, lines, cx, y0, size, fill=CREAM, stroke=INK, lw=12, line_h=1.12, alpha=1.0, pop=1.0, shadow=True):
    if not lines:
        return y0
    ctx.save()
    ctx.translate(cx, y0); ctx.scale(pop, pop); ctx.translate(-cx, -y0)
    for i, ln in enumerate(lines):
        yy = y0 + i * size * line_h
        if shadow:
            draw_text(ctx, ln, cx + 2, yy + 5, size, fill=(0.35, 0.18, 0.08), stroke=None, lw=0, alpha=0.35 * alpha)
        draw_text(ctx, ln, cx, yy, size, fill=fill, stroke=stroke, lw=lw, alpha=alpha)
    ctx.restore()
    return y0 + len(lines) * size * line_h

# ---------------------------------------------------------------- background scenes
def bg_base(ctx, wall, wall2, floor, scene, t):
    src(ctx, wall); ctx.paint()
    # 竖条纹墙纸（低对比）
    for i in range(0, 14):
        if i % 2 == 0:
            src(ctx, wall2, 0.35)
            ctx.rectangle(i * 42, 0, 42, 690); ctx.fill()
    src(ctx, floor); ctx.rectangle(0, 690, W, H - 690); ctx.fill()
    # 地板木纹
    src(ctx, INK, 0.08)
    for x in range(-40, W + 60, 92):
        ctx.move_to(x, 700); ctx.line_to(x - 30, H); ctx.set_line_width(2); ctx.stroke()
    for y in (748, 820, 900):
        ctx.move_to(0, y); ctx.line_to(W, y); ctx.set_line_width(2); ctx.stroke()
    # 踢脚线
    src(ctx, INK, 0.85); ctx.rectangle(0, 680, W, 12); ctx.fill()
    src(ctx, CREAM, 0.55); ctx.rectangle(0, 682, W, 4); ctx.fill()

def draw_window(ctx, x, y, w, h, night=False, t=0.0):
    rrect(ctx, x - 10, y - 10, w + 20, h + 20, 18, fill=CREAM, stroke=INK, lw=8)
    rrect(ctx, x, y, w, h, 10, fill=(0.16, 0.20, 0.42) if night else (0.74, 0.90, 0.98), stroke=INK, lw=6)
    if night:
        ell(ctx, x + w * 0.72, y + h * 0.30, 28, 28, fill=(1, 0.94, 0.68), stroke=INK, lw=4)
        ell(ctx, x + w * 0.82, y + h * 0.26, 23, 23, fill=(0.16, 0.20, 0.42), stroke=None, lw=0)
        for i, (dx, dy) in enumerate([(0.2, 0.22), (0.35, 0.6), (0.55, 0.48), (0.15, 0.75)]):
            star(ctx, x + w * dx, y + h * dy, 5 + (i % 2) * 2, fill=(1, 0.93, 0.6), stroke=None, lw=0, rot=t * 0.1 + i)
    else:
        # 云朵慢慢飘
        cx = x + w * (0.35 + 0.1 * math.sin(t * 0.35))
        for dx, dy, rr in [(0, 0, 26), (28, -8, 22), (-26, 6, 20)]:
            ell(ctx, cx + dx, y + h * 0.38 + dy, rr, rr * 0.7, fill=WHITE, stroke=None, lw=0, alpha=0.92)
    src(ctx, INK); ctx.set_line_width(7)
    ctx.move_to(x + w / 2, y); ctx.line_to(x + w / 2, y + h); ctx.stroke()
    ctx.move_to(x, y + h / 2); ctx.line_to(x + w, y + h / 2); ctx.stroke()
    # 窗台
    rrect(ctx, x - 16, y + h, w + 32, 16, 6, fill=TAU, stroke=INK, lw=6)

def scene_bedroom(ctx, t, prop):
    bg_base(ctx, (0.92, 0.87, 0.97), (0.86, 0.78, 0.94), (0.88, 0.73, 0.55), "bedroom", t)
    draw_window(ctx, 52, 235, 160, 150, night=False, t=t)
    # 挂画
    rrect(ctx, 365, 245, 120, 90, 10, fill=CREAM, stroke=INK, lw=6)
    rrect(ctx, 377, 257, 96, 66, 6, fill=(0.99, 0.78, 0.58), stroke=INK, lw=4)
    heart(ctx, 425, 292, 18, fill=PINK, stroke=INK, lw=4)
    # 星星装饰
    for i, (sx, sy) in enumerate([(270, 300), (330, 390), (90, 470)]):
        star(ctx, sx, sy, 10 + 2 * math.sin(t * 2 + i), fill=(1, 0.9, 0.5), stroke=None, lw=0, rot=t * 0.3 + i)
    # 床
    bx, by = 90, 600
    rrect(ctx, bx + 250, by - 115, 40, 185, 14, fill=(0.64, 0.43, 0.31), stroke=INK, lw=8)  # 床头板
    rrect(ctx, bx, by, 380, 92, 28, fill=(0.98, 0.95, 0.88), stroke=INK, lw=9)             # 床垫
    # 紫色被子
    rrect(ctx, bx + 105, by + 18, 275, 78, 24, fill=(0.79, 0.68, 0.92), stroke=INK, lw=8)
    stroke_line(ctx, [(bx + 160, by + 34), (bx + 150, by + 86)], INK, 5, 0.25)
    stroke_line(ctx, [(bx + 235, by + 34), (bx + 225, by + 86)], INK, 5, 0.25)
    stroke_line(ctx, [(bx + 310, by + 34), (bx + 300, by + 86)], INK, 5, 0.25)
    # 枕头
    ell(ctx, bx + 78, by + 26, 58, 32, fill=WHITE, stroke=INK, lw=8)
    rrect(ctx, bx + 30, by + 98, 380, 26, 10, fill=(0.66, 0.45, 0.32), stroke=INK, lw=8)
    # 小床头柜 + 台灯
    rrect(ctx, 26, 590, 68, 110, 10, fill=(0.82, 0.64, 0.47), stroke=INK, lw=7)
    rrect(ctx, 44, 555, 32, 35, 6, fill=(0.98, 0.88, 0.58), stroke=INK, lw=6)
    poly(ctx, [(36, 558), (84, 558), (72, 528), (48, 528)], fill=(0.98, 0.84, 0.55), stroke=INK, lw=6)
    # 地毯
    ell(ctx, 285, 760, 200, 38, fill=(0.96, 0.80, 0.80), stroke=INK, lw=6, alpha=0.95)
    ell(ctx, 285, 760, 165, 28, fill=None, stroke=WHITE, lw=4, alpha=0.6)

def scene_living(ctx, t, prop):
    bg_base(ctx, (0.98, 0.92, 0.82), (0.95, 0.86, 0.73), (0.88, 0.73, 0.55), "living", t)
    draw_window(ctx, 42, 235, 150, 140, night=False, t=t)
    # 挂钟
    ell(ctx, 300, 285, 38, 38, fill=CREAM, stroke=INK, lw=7)
    ell(ctx, 300, 285, 27, 27, fill=WHITE, stroke=INK, lw=4)
    ang = t * 0.6
    stroke_line(ctx, [(300, 285), (300 + 16 * math.sin(ang), 285 - 16 * math.cos(ang))], INK, 4)
    stroke_line(ctx, [(300, 285), (300 + 20, 285)], INK, 4)
    # 小挂画
    rrect(ctx, 390, 225, 105, 95, 10, fill=CREAM, stroke=INK, lw=6)
    poly(ctx, [(408, 300), (440, 250), (466, 285), (485, 262), (485, 300)], fill=(0.6, 0.82, 0.6), stroke=INK, lw=4)
    ell(ctx, 412, 250, 11, 11, fill=YELLOW, stroke=INK, lw=3)
    if prop == "tree":
        # 圣诞树
        tx, ty = 405, 520
        rrect(ctx, tx - 16, ty + 160, 32, 52, 8, fill=(0.62, 0.42, 0.27), stroke=INK, lw=7)
        for i, (w, ytop, h) in enumerate([(130, 0, 100), (165, 72, 110), (200, 148, 120)]):
            poly(ctx, [(tx - w / 2, ty + ytop + h), (tx, ty + ytop), (tx + w / 2, ty + ytop + h)], fill=(0.28, 0.58, 0.42) if i % 2 == 0 else (0.34, 0.66, 0.47), stroke=INK, lw=8)
        star(ctx, tx, ty - 12, 24, fill=YELLOW, stroke=INK, lw=5, rot=math.sin(t * 2) * 0.12)
        for i, (dx, dy, cc) in enumerate([(-42, 90, RED), (38, 110, YELLOW), (-15, 155, (0.4, 0.66, 0.95)), (48, 190, PINK), (-58, 210, YELLOW), (14, 245, RED)]):
            ell(ctx, tx + dx, ty + dy, 9, 9, fill=cc, stroke=INK, lw=4, alpha=0.95)
            if i % 2 == 0:
                star(ctx, tx + dx, ty + dy, 6 + 2 * math.sin(t * 3 + i), fill=YELLOW, stroke=None, lw=0)
        # 礼物盒
        rrect(ctx, tx - 78, ty + 220, 56, 46, 8, fill=PINK, stroke=INK, lw=7)
        rrect(ctx, tx - 60, ty + 214, 20, 58, 5, fill=YELLOW, stroke=INK, lw=4)
        rrect(ctx, tx + 26, ty + 232, 44, 36, 7, fill=(0.45, 0.7, 0.95), stroke=INK, lw=7)
    else:
        # 沙发
        rrect(ctx, 325, 560, 195, 160, 38, fill=(0.63, 0.84, 0.78), stroke=INK, lw=9)
        rrect(ctx, 345, 595, 72, 92, 22, fill=(0.72, 0.89, 0.83), stroke=INK, lw=7)
        rrect(ctx, 428, 595, 72, 92, 22, fill=(0.72, 0.89, 0.83), stroke=INK, lw=7)
        rrect(ctx, 338, 688, 26, 38, 8, fill=(0.55, 0.37, 0.25), stroke=INK, lw=6)
        rrect(ctx, 480, 688, 26, 38, 8, fill=(0.55, 0.37, 0.25), stroke=INK, lw=6)
        ell(ctx, 440, 590, 34, 26, fill=(0.99, 0.82, 0.55), stroke=INK, lw=6)
    # 地毯
    ell(ctx, 230, 765, 190, 36, fill=(0.97, 0.81, 0.55), stroke=INK, lw=6)
    ell(ctx, 230, 765, 155, 25, fill=None, stroke=CREAM, lw=4, alpha=0.65)

def scene_door(ctx, t, prop):
    bg_base(ctx, (0.96, 0.89, 0.78), (0.92, 0.83, 0.69), (0.84, 0.68, 0.50), "door", t)
    # 门框与门
    rrect(ctx, 60, 210, 165, 490, 10, fill=(0.72, 0.50, 0.33), stroke=INK, lw=9)
    rrect(ctx, 75, 225, 135, 475, 8, fill=(0.82, 0.60, 0.40), stroke=INK, lw=7)
    rrect(ctx, 92, 250, 100, 160, 8, fill=None, stroke=INK, lw=5, alpha=0.55)
    rrect(ctx, 92, 440, 100, 210, 8, fill=None, stroke=INK, lw=5, alpha=0.55)
    ell(ctx, 190, 500, 11, 11, fill=YELLOW, stroke=INK, lw=5)
    # 墙面开关 / 挂钩
    rrect(ctx, 390, 305, 32, 46, 8, fill=CREAM, stroke=INK, lw=5)
    # 雨伞桶
    rrect(ctx, 470, 620, 46, 76, 10, fill=(0.58, 0.72, 0.85), stroke=INK, lw=6)
    stroke_line(ctx, [(493, 620), (493, 520)], INK, 7)
    curve(ctx, [(493, 530), (510, 510), (524, 540), (510, 565)], RED, 10, outline=INK, outline_lw=6)
    # 鞋堆
    if prop == "shoes":
        shoes = [(340, 705, (0.45, 0.69, 0.94)), (410, 690, PINK), (370, 745, YELLOW), (450, 730, (0.55, 0.82, 0.62)), (305, 750, (0.85, 0.55, 0.8))]
        for i, (sx, sy, col) in enumerate(shoes):
            wob = 0.05 * math.sin(t * 2 + i)
            ctx.save(); ctx.translate(sx, sy); ctx.rotate(wob + (i % 2 - 0.5) * 0.12)
            rrect(ctx, -40, -18, 72, 30, 12, fill=col, stroke=INK, lw=7)
            rrect(ctx, 12, -30, 32, 28, 10, fill=col, stroke=INK, lw=7)
            rrect(ctx, -40, 4, 82, 12, 5, fill=WHITE, stroke=INK, lw=5)
            stroke_line(ctx, [(-10, -12), (10, -12)], WHITE, 4, 0.9)
            stroke_line(ctx, [(-10, -4), (10, -4)], WHITE, 4, 0.9)
            ctx.restore()
    # 地垫
    rrect(ctx, 265, 755, 250, 42, 14, fill=(0.90, 0.78, 0.58), stroke=INK, lw=6)

def scene_kitchen(ctx, t, prop):
    bg_base(ctx, (1.0, 0.94, 0.80), (0.98, 0.89, 0.68), (0.88, 0.78, 0.62), "kitchen", t)
    # 瓷砖墙
    src(ctx, INK, 0.12); ctx.set_line_width(2)
    for x in range(0, W + 1, 60):
        ctx.move_to(x, 360); ctx.line_to(x, 680); ctx.stroke()
    for y in range(360, 681, 60):
        ctx.move_to(0, y); ctx.line_to(W, y); ctx.stroke()
    # 吊柜
    rrect(ctx, 40, 235, 180, 115, 12, fill=(0.96, 0.86, 0.69), stroke=INK, lw=8)
    rrect(ctx, 135, 235, 5, 115, 2, fill=INK, stroke=None, lw=0)
    ell(ctx, 118, 292, 6, 6, fill=INK)
    ell(ctx, 158, 292, 6, 6, fill=INK)
    # 窗户
    draw_window(ctx, 330, 230, 150, 130, night=False, t=t)
    # 操作台 + 橱柜
    rrect(ctx, 40, 590, 460, 34, 12, fill=(0.82, 0.66, 0.47), stroke=INK, lw=8)
    rrect(ctx, 60, 624, 420, 132, 12, fill=(0.70, 0.84, 0.77), stroke=INK, lw=8)
    rrect(ctx, 85, 645, 170, 90, 10, fill=None, stroke=INK, lw=5, alpha=0.55)
    rrect(ctx, 285, 645, 170, 90, 10, fill=None, stroke=INK, lw=5, alpha=0.55)
    # 灶台上的锅
    rrect(ctx, 110, 545, 92, 48, 14, fill=(0.85, 0.87, 0.90), stroke=INK, lw=7)
    ell(ctx, 156, 545, 46, 12, fill=(0.93, 0.95, 0.97), stroke=INK, lw=6)
    curve(ctx, [(156, 545), (176, 520 - 5 * math.sin(t * 2)), (186, 500), (170, 475 - 8 * math.sin(t * 2))], WHITE, 7, alpha=0.75)
    # 食盆
    if prop == "bowl":
        bx, by = 395, 725
        ell(ctx, bx, by + 28, 74, 18, fill=INK, stroke=None, lw=0, alpha=0.18)
        ctx.new_path(); ctx.arc(bx, by - 8, 62, 0, math.pi); ctx.close_path()
        src(ctx, RED); ctx.fill_preserve(); src(ctx, INK); ctx.set_line_width(8); ctx.stroke()
        ell(ctx, bx, by - 8, 62, 16, fill=(0.98, 0.80, 0.43), stroke=INK, lw=7)
        for i, (dx, dy) in enumerate([(-30, -14), (-8, -20), (18, -16), (36, -10), (-18, -6), (8, -8)]):
            ell(ctx, bx + dx, by + dy, 9, 6, fill=(0.65, 0.38, 0.18), stroke=INK, lw=3)
    # 地面小地垫
    ell(ctx, 230, 775, 165, 28, fill=(0.96, 0.84, 0.64), stroke=INK, lw=5, alpha=0.9)

def scene_desk(ctx, t, prop):
    bg_base(ctx, (0.85, 0.92, 0.97), (0.78, 0.87, 0.94), (0.82, 0.69, 0.52), "desk", t)
    draw_window(ctx, 345, 225, 145, 135, night=False, t=t)
    # 软木板 / 便签
    rrect(ctx, 45, 240, 175, 120, 12, fill=(0.88, 0.72, 0.50), stroke=INK, lw=8)
    notes = [(70, 270, (1, 0.87, 0.48)), (125, 265, (0.98, 0.72, 0.72)), (75, 315, (0.72, 0.88, 0.74)), (140, 315, (0.74, 0.84, 0.98))]
    for i, (nx, ny, cc) in enumerate(notes):
        rrect(ctx, nx, ny, 38, 32, 4, fill=cc, stroke=INK, lw=4, alpha=0.95)
        ell(ctx, nx + 19, ny + 5, 3, 3, fill=RED, stroke=None, lw=0)
    # 书桌
    rrect(ctx, 55, 600, 430, 28, 10, fill=(0.77, 0.57, 0.37), stroke=INK, lw=8)
    rrect(ctx, 80, 628, 26, 120, 6, fill=(0.62, 0.44, 0.29), stroke=INK, lw=7)
    rrect(ctx, 434, 628, 26, 120, 6, fill=(0.62, 0.44, 0.29), stroke=INK, lw=7)
    # 笔记本电脑
    rrect(ctx, 120, 510, 150, 92, 10, fill=(0.30, 0.35, 0.42), stroke=INK, lw=8)
    rrect(ctx, 132, 522, 126, 68, 5, fill=(0.55, 0.78, 0.95), stroke=INK, lw=5)
    # 屏幕里的简单代码线
    for i, ww in enumerate([70, 95, 50]):
        stroke_line(ctx, [(144, 538 + i * 15), (144 + ww, 538 + i * 15)], WHITE if i != 1 else YELLOW, 5, 0.85)
    rrect(ctx, 108, 590, 174, 14, 5, fill=(0.75, 0.78, 0.82), stroke=INK, lw=6)
    # 杯子
    rrect(ctx, 310, 548, 42, 52, 10, fill=(0.97, 0.86, 0.66), stroke=INK, lw=7)
    ctx.new_path(); ctx.arc(354, 574, 16, -1.2, 1.2); src(ctx, INK); ctx.set_line_width(7); ctx.stroke()
    curve(ctx, [(331, 540), (338, 520 - 3 * math.sin(t * 2)), (324, 512), (320, 498)], WHITE, 5, alpha=0.7)
    # 小盆栽
    rrect(ctx, 420, 548, 44, 46, 8, fill=(0.85, 0.55, 0.42), stroke=INK, lw=6)
    for dx, ang in [(-10, -0.5), (8, 0.2), (0, 0)]:
        ctx.save(); ctx.translate(442 + dx, 545); ctx.rotate(ang + 0.08 * math.sin(t * 1.5 + dx)); ell(ctx, 0, -32, 16, 36, fill=GREEN, stroke=INK, lw=5); ctx.restore()
    ell(ctx, 250, 772, 170, 28, fill=(0.92, 0.84, 0.68), stroke=INK, lw=5, alpha=0.95)

def scene_park(ctx, t, prop):
    # 天空
    src(ctx, (0.73, 0.88, 0.96)); ctx.paint()
    # 太阳
    ell(ctx, 455, 175, 55, 55, fill=(1.0, 0.88, 0.48), stroke=INK, lw=6)
    for i in range(10):
        ang = i * math.tau / 10 + t * 0.15
        stroke_line(ctx, [(455 + math.cos(ang) * 66, 175 + math.sin(ang) * 66), (455 + math.cos(ang) * 84, 175 + math.sin(ang) * 84)], (1.0, 0.85, 0.42), 7)
    # 云
    for i, (cx, cy, sc) in enumerate([(110, 210, 1.0), (300, 150, 0.75), (500, 270, 0.55)]):
        x = (cx - t * (8 + i * 3)) % 640 - 40
        for dx, dy, rr in [(-30, 5, 30), (0, -8, 38), (34, 2, 28)]:
            ell(ctx, x + dx * sc, cy + dy * sc, rr * sc, rr * 0.7 * sc, fill=WHITE, stroke=None, lw=0, alpha=0.92)
    # 远处山丘与树
    ell(ctx, 130, 690, 300, 150, fill=(0.64, 0.83, 0.65), stroke=INK, lw=6)
    ell(ctx, 470, 700, 280, 140, fill=(0.58, 0.79, 0.61), stroke=INK, lw=6)
    # 树
    for tx, sc in [(85, 1.0), (455, 0.85)]:
        rrect(ctx, tx - 12 * sc, 520, 24 * sc, 150 * sc, 8, fill=(0.62, 0.43, 0.29), stroke=INK, lw=8)
        for dx, dy, rr in [(-45, -30, 58), (35, -42, 64), (0, -85, 68)]:
            ell(ctx, tx + dx * sc, 520 + dy * sc, rr * sc, rr * 0.82 * sc, fill=(0.35, 0.66, 0.43), stroke=INK, lw=8)
    # 草地 + 小路
    src(ctx, (0.64, 0.85, 0.58)); ctx.rectangle(0, 680, W, 280); ctx.fill()
    src(ctx, INK); ctx.rectangle(0, 680, W, 10); ctx.fill()
    poly(ctx, [(190, 960), (350, 960), (305, 690), (245, 690)], fill=(0.96, 0.88, 0.72), stroke=INK, lw=6)
    # 小花
    for i, (fx, fy) in enumerate([(95, 790), (160, 850), (410, 800), (455, 870), (70, 900)]):
        sw = 0.08 * math.sin(t * 2 + i)
        stroke_line(ctx, [(fx, fy), (fx + 12 * sw, fy - 32)], (0.25, 0.55, 0.32), 5)
        for k in range(5):
            ang = k * math.tau / 5
            ell(ctx, fx + 12 * sw + math.cos(ang) * 11, fy - 36 + math.sin(ang) * 11, 9, 9, fill=[PINK, YELLOW, (0.95, 0.95, 0.99)][i % 3], stroke=INK, lw=4)
        ell(ctx, fx + 12 * sw, fy - 36, 6, 6, fill=YELLOW, stroke=INK, lw=3)

def scene_night(ctx, t, prop):
    bg_base(ctx, (0.91, 0.79, 0.68), (0.86, 0.72, 0.60), (0.78, 0.62, 0.47), "night", t)
    draw_window(ctx, 60, 225, 190, 165, night=True, t=t)
    # 落地灯暖光
    curve(ctx, [(430, 640), (430, 520), (430, 470), (430, 440)], INK, 8)
    poly(ctx, [(382, 440), (478, 440), (458, 358), (402, 358)], fill=(1.0, 0.90, 0.58), stroke=INK, lw=8)
    ell(ctx, 430, 645, 52, 14, fill=(0.62, 0.44, 0.30), stroke=INK, lw=7)
    # 光晕
    for rr, a in [(150, 0.08), (110, 0.10), (75, 0.12)]:
        ell(ctx, 430, 470, rr, rr, fill=(1.0, 0.90, 0.55), stroke=None, lw=0, alpha=a)
    # 小沙发
    rrect(ctx, 295, 585, 205, 150, 34, fill=(0.70, 0.62, 0.78), stroke=INK, lw=9)
    rrect(ctx, 320, 615, 68, 84, 20, fill=(0.78, 0.71, 0.85), stroke=INK, lw=7)
    rrect(ctx, 400, 615, 68, 84, 20, fill=(0.78, 0.71, 0.85), stroke=INK, lw=7)
    # 星星让房间更暖
    for i, (sx, sy) in enumerate([(300, 250), (355, 300)]):
        star(ctx, sx, sy, 9 + 2 * math.sin(t * 2 + i), fill=(1, 0.92, 0.6), stroke=None, lw=0, rot=t * 0.2)
    ell(ctx, 230, 765, 190, 38, fill=(0.58, 0.46, 0.62), stroke=INK, lw=6, alpha=0.75)

SCENE_DRAW = {
    "bedroom": scene_bedroom, "living": scene_living, "door": scene_door, "kitchen": scene_kitchen,
    "desk": scene_desk, "park": scene_park, "night": scene_night,
}

def draw_prop_toolbox(ctx, x, y, t):
    rrect(ctx, x - 58, y - 46, 116, 86, 12, fill=(0.90, 0.37, 0.33), stroke=INK, lw=8)
    rrect(ctx, x - 26, y - 68, 52, 28, 8, fill=None, stroke=INK, lw=7)
    rrect(ctx, x - 58, y - 8, 116, 12, 3, fill=(0.98, 0.86, 0.52), stroke=INK, lw=4)
    rrect(ctx, x + 20, y - 4, 12, 20, 3, fill=(0.98, 0.86, 0.52), stroke=INK, lw=4)
    # 扳手
    stroke_line(ctx, [(x - 34, y - 50), (x - 34, y - 92)], (0.75, 0.79, 0.84), 10)
    ell(ctx, x - 34, y - 100, 14, 14, fill=None, stroke=INK, lw=6)
    # 小锤子
    stroke_line(ctx, [(x + 26, y - 50), (x + 38, y - 92)], TAU, 9)
    rrect(ctx, x + 22, y - 110, 38, 24, 5, fill=(0.55, 0.68, 0.82), stroke=INK, lw=6)
    # 治愈创可贴图标
    ell(ctx, x + 58, y + 44, 22, 22, fill=(0.45, 0.84, 0.78), stroke=INK, lw=5)
    stroke_line(ctx, [(x + 48, y + 44), (x + 68, y + 44)], WHITE, 5)
    stroke_line(ctx, [(x + 58, y + 34), (x + 58, y + 54)], WHITE, 5)
    star(ctx, x - 72, y - 86 + 4 * math.sin(t * 3), 10, fill=YELLOW, stroke=INK, lw=4)
    star(ctx, x + 78, y - 64, 7, fill=YELLOW, stroke=INK, lw=3)

def draw_prop_toy(ctx, x, y, t):
    # 逗猫棒
    stroke_line(ctx, [(x - 60, y - 40), (x + 35, y - 130)], (0.55, 0.38, 0.24), 9)
    px = x + 35 + 20 * math.sin(t * 3)
    py = y - 130 - 12 * math.sin(t * 3 + 1)
    stroke_line(ctx, [(x + 35, y - 130), (px, py)], INK, 3)
    for i in range(5):
        ang = t * 4 + i * math.tau / 5
        ell(ctx, px + math.cos(ang) * 22, py + math.sin(ang) * 18, 15, 11, fill=PINK, stroke=INK, lw=4, rot=ang)

# ---------------------------------------------------------------- cute character drawing
def _blink(t, seed=0.0, period=2.7, dur=0.14):
    x = (t + seed) % period
    return x < dur

def _eye(ctx, ex, ey, mood, blink, side=-1, color=INK):
    if blink or mood == "sleepy":
        ctx.new_path(); ctx.arc(ex, ey, 17, 0.15 * math.pi, 0.85 * math.pi)
        src(ctx, color); ctx.set_line_width(7); ctx.set_line_cap(cairo.LINE_CAP_ROUND); ctx.stroke()
        return
    if mood == "shock":
        ell(ctx, ex, ey, 20, 23, fill=WHITE, stroke=color, lw=6)
        ell(ctx, ex + side * 2, ey + 2, 6, 7, fill=color, stroke=None, lw=0)
        return
    rx, ry = (17, 21) if mood in ("happy", "proud", "smug") else (14, 17)
    ell(ctx, ex, ey, rx, ry, fill=color, stroke=None, lw=0)
    # 大眼睛高光
    ell(ctx, ex - rx * 0.30, ey - ry * 0.38, rx * 0.32, ry * 0.32, fill=WHITE, stroke=None, lw=0)
    ell(ctx, ex + rx * 0.28, ey + ry * 0.28, rx * 0.16, ry * 0.16, fill=WHITE, stroke=None, lw=0, alpha=0.8)
    if mood == "confused":
        stroke_line(ctx, [(ex - 16 * side, ey - 32), (ex + 12 * side, ey - 38)], INK, 5)

def _muzzle_mouth(ctx, cx, cy, mood, is_dog=False):
    # 鼻
    if is_dog:
        ell(ctx, cx, cy - 8, 15, 11, fill=INK, stroke=None, lw=0)
        ell(ctx, cx - 4, cy - 12, 4, 3, fill=WHITE, stroke=None, lw=0)
    else:
        ell(ctx, cx, cy - 8, 9, 7, fill=(0.90, 0.45, 0.52), stroke=INK, lw=3)
    if mood == "shock":
        ell(ctx, cx, cy + 18, 13, 15, fill=(0.55, 0.25, 0.22), stroke=INK, lw=4)
        return
    # 猫嘴 w / 狗嘴
    ctx.new_path(); ctx.arc(cx - 12, cy + 7, 12, 0.12 * math.pi, 0.88 * math.pi)
    src(ctx, INK); ctx.set_line_width(5); ctx.set_line_cap(cairo.LINE_CAP_ROUND); ctx.stroke()
    ctx.new_path(); ctx.arc(cx + 12, cy + 7, 12, 0.12 * math.pi, 0.88 * math.pi)
    ctx.stroke()
    if is_dog and mood in ("happy", "wag", "proud"):
        ell(ctx, cx, cy + 19, 9, 12, fill=(0.95, 0.55, 0.58), stroke=INK, lw=3)

def draw_cat(ctx, cx, base_y, scale, t, mood, action, seed=0.0):
    ctx.save()
    bob = math.sin(t * 2.4 + seed) * 4
    tx, rot = 0.0, 0.0
    if action == "shock":
        bob -= abs(math.sin(t * 9.5 + seed)) * 20
        tx = math.sin(t * 42 + seed) * 6
    elif action == "peek":
        tx = math.sin(t * 1.9 + seed) * 10
        rot = math.sin(t * 2.2 + seed) * 0.035
    elif action == "proud":
        bob -= abs(math.sin(t * 3.6 + seed)) * 7
        rot = math.sin(t * 3.0 + seed) * 0.02
    elif action == "wag":
        bob -= abs(math.sin(t * 6.5 + seed)) * 8
    ctx.translate(cx + tx, base_y + bob)
    ctx.rotate(rot)
    ctx.scale(scale, scale)
    # 尾巴（先画，在身体后面）
    tail_wag = math.sin(t * (5.5 if action == "wag" else 2.8) + seed) * (0.38 if action == "wag" else 0.22)
    ctx.save(); ctx.translate(62, -88); ctx.rotate(tail_wag)
    pts = [(0, 0), (62, 16), (98, -42), (82, -112)]
    curve(ctx, pts, ORANGE, 24, outline=INK, outline_lw=17)
    curve(ctx, [(28, -16), (54, -58), (62, -86), (74, -102)], ORANGE_D, 7, alpha=0.75)
    ctx.restore()
    # 身体
    ell(ctx, 0, -98, 92, 106, fill=ORANGE, stroke=INK, lw=9)
    ell(ctx, 0, -78, 58, 74, fill=CREAM, stroke=None, lw=0)
    # 身体条纹
    for i, (sx, sy, dx) in enumerate([(-58, -150, 24), (-70, -112, 24), (58, -150, -24), (70, -112, -24)]):
        stroke_line(ctx, [(sx, sy), (sx + dx, sy - 7)], ORANGE_D, 7, 0.9)
    # 后脚/前爪
    if action == "knead":
        for i, px in enumerate((-42, 42)):
            py = -8 - 34 * (0.5 + 0.5 * math.sin(t * 7 + i * math.pi))
            ell(ctx, px, py, 38, 23, fill=WHITE, stroke=INK, lw=8)
            for k in (-1, 0, 1):
                stroke_line(ctx, [(px + k * 12, py + 8), (px + k * 12, py + 14)], INK, 3, 0.55)
            if py < -24:
                stroke_line(ctx, [(px - 28, py - 24), (px - 38, py - 36)], ORANGE_D, 4, 0.6)
                stroke_line(ctx, [(px + 28, py - 24), (px + 38, py - 36)], ORANGE_D, 4, 0.6)
    else:
        ell(ctx, -44, -8, 38, 23, fill=WHITE, stroke=INK, lw=8)
        ell(ctx, 44, -8, 38, 23, fill=WHITE, stroke=INK, lw=8)
        for px in (-44, 44):
            for k in (-1, 0, 1):
                stroke_line(ctx, [(px + k * 12, 4), (px + k * 12, 10)], INK, 3, 0.55)
    # 耳朵
    poly(ctx, [(-104, -298), (-122, -398), (-32, -340)], fill=ORANGE, stroke=INK, lw=9)
    poly(ctx, [(104, -298), (122, -398), (32, -340)], fill=ORANGE, stroke=INK, lw=9)
    poly(ctx, [(-98, -316), (-108, -374), (-52, -340)], fill=(0.98, 0.76, 0.74), stroke=None, lw=0)
    poly(ctx, [(98, -316), (108, -374), (52, -340)], fill=(0.98, 0.76, 0.74), stroke=None, lw=0)
    # 头
    ell(ctx, 0, -246, 118, 102, fill=ORANGE, stroke=INK, lw=10)
    # 额头花纹
    for dx, ln in [(-22, 26), (0, 32), (22, 26)]:
        stroke_line(ctx, [(dx, -334), (dx * 0.8, -334 + ln)], ORANGE_D, 7, 0.95)
    # 白嘴巴区域
    ell(ctx, 0, -204, 62, 48, fill=CREAM, stroke=None, lw=0)
    ell(ctx, -28, -208, 34, 30, fill=CREAM, stroke=None, lw=0)
    ell(ctx, 28, -208, 34, 30, fill=CREAM, stroke=None, lw=0)
    # 腮红
    ell(ctx, -82, -222, 18, 12, fill=PINK, stroke=None, lw=0, alpha=0.55)
    ell(ctx, 82, -222, 18, 12, fill=PINK, stroke=None, lw=0, alpha=0.55)
    # 眼睛
    blink = _blink(t, seed, 2.9)
    _eye(ctx, -43, -262, mood, blink, side=-1)
    _eye(ctx, 43, -262, mood, blink, side=1)
    # 鼻子嘴巴
    _muzzle_mouth(ctx, 0, -218, mood, is_dog=False)
    # 胡须
    for sgn in (-1, 1):
        for dy, ang in [(-6, -0.10), (8, 0.16)]:
            stroke_line(ctx, [(sgn * 62, -212 + dy), (sgn * 108, -212 + dy + ang * 60)], INK, 4, 0.65)
    ctx.restore()

def draw_dog(ctx, cx, base_y, scale, t, mood, action, seed=1.0):
    ctx.save()
    bob = math.sin(t * 2.6 + seed) * 4
    tx, rot = 0.0, 0.0
    if action == "wag":
        bob -= abs(math.sin(t * 5.5 + seed)) * 16
        tx = math.sin(t * 4.2 + seed) * 8
    elif action == "shock":
        bob -= abs(math.sin(t * 9.5 + seed)) * 22
        tx = math.sin(t * 42 + seed) * 6
    elif action == "peek":
        tx = -math.sin(t * 1.9 + seed) * 10
        rot = -math.sin(t * 2.2 + seed) * 0.035
    elif action == "proud":
        bob -= abs(math.sin(t * 3.6 + seed)) * 7
        rot = math.sin(t * 3.0 + seed) * 0.02
    ctx.translate(cx + tx, base_y + bob)
    ctx.rotate(rot)
    ctx.scale(scale, scale)
    # 尾巴（快速摇摆）
    tail_wag = math.sin(t * (9 if action == "wag" else 4) + seed) * (0.62 if action == "wag" else 0.3)
    ctx.save(); ctx.translate(56, -82); ctx.rotate(tail_wag)
    curve(ctx, [(0, 0), (54, -16), (78, -62), (58, -100)], DOG_BODY, 23, outline=INK, outline_lw=16)
    curve(ctx, [(58, -100), (56, -112), (38, -118), (34, -104)], DOG_EAR, 16, outline=INK, outline_lw=8)
    ctx.restore()
    # 身体
    ell(ctx, 0, -92, 88, 100, fill=DOG_BODY, stroke=INK, lw=9)
    ell(ctx, 0, -74, 52, 68, fill=(1.0, 0.96, 0.86), stroke=None, lw=0)
    # 棕色小背斑
    ell(ctx, -46, -122, 26, 20, fill=DOG_EAR, stroke=None, lw=0, alpha=0.55)
    # 脚
    for i, px in enumerate((-40, 40)):
        py = -8
        if action == "wag":
            py -= abs(math.sin(t * 6 + i * math.pi)) * 10
        ell(ctx, px, py, 35, 22, fill=(1.0, 0.95, 0.84), stroke=INK, lw=8)
        for k in (-1, 0, 1):
            stroke_line(ctx, [(px + k * 11, py + 4), (px + k * 11, py + 10)], INK, 3, 0.5)
    # 垂耳
    for sgn in (-1, 1):
        ctx.save()
        ctx.translate(sgn * 96, -302)
        ctx.rotate(sgn * (0.20 + 0.05 * math.sin(t * 2.5 + seed)))
        ell(ctx, 0, 48, 38, 78, fill=DOG_EAR, stroke=INK, lw=9)
        ctx.restore()
    # 头
    ell(ctx, 0, -230, 112, 98, fill=DOG_BODY, stroke=INK, lw=10)
    # 左眼棕色斑
    ell(ctx, -40, -256, 38, 42, fill=DOG_EAR, stroke=None, lw=0, alpha=0.85, rot=-0.15)
    # 头顶小呆毛
    curve(ctx, [(-10, -326), (-18, -350), (4, -344), (6, -356)], DOG_EAR, 11, outline=INK, outline_lw=7)
    # 腮红
    ell(ctx, -78, -206, 18, 12, fill=PINK, stroke=None, lw=0, alpha=0.5)
    ell(ctx, 78, -206, 18, 12, fill=PINK, stroke=None, lw=0, alpha=0.5)
    # 眼睛
    blink = _blink(t, seed + 0.6, 3.1)
    _eye(ctx, -40, -248, mood, blink, side=-1)
    _eye(ctx, 40, -248, mood, blink, side=1)
    # 白嘴巴
    ell(ctx, 0, -188, 58, 42, fill=(1.0, 0.97, 0.90), stroke=None, lw=0)
    _muzzle_mouth(ctx, 0, -201, mood, is_dog=True)
    ctx.restore()

def draw_robot(ctx, cx, base_y, scale, t, mood, action, seed=0.0, body=(0.55, 0.80, 0.95), accent=(0.22, 0.52, 0.78)):
    ctx.save()
    bob = math.sin(t * 2.4 + seed) * 3
    tx, rot = 0.0, 0.0
    if action == "shock":
        bob -= abs(math.sin(t * 9.5 + seed)) * 20
        tx = math.sin(t * 42 + seed) * 6
    elif action == "peek":
        tx = math.sin(t * 1.9 + seed) * 10
        rot = math.sin(t * 2.2 + seed) * 0.035
    elif action == "proud":
        bob -= abs(math.sin(t * 3.6 + seed)) * 7
    elif action == "wag":
        bob -= abs(math.sin(t * 6.5 + seed)) * 8
    ctx.translate(cx + tx, base_y + bob)
    ctx.rotate(rot); ctx.scale(scale, scale)
    # 天线
    stroke_line(ctx, [(0, -286), (0, -356)], accent, 8)
    ell(ctx, 0, -366, 15, 15, fill=YELLOW, stroke=INK, lw=6)
    # 轮子/脚
    for px in (-46, 46):
        ell(ctx, px, -18, 34, 28, fill=accent, stroke=INK, lw=8)
        ell(ctx, px, -18, 13, 11, fill=CREAM, stroke=INK, lw=4)
    # 方盒子身体
    rrect(ctx, -82, -284, 164, 210, 32, fill=body, stroke=INK, lw=9)
    rrect(ctx, -105, -246, 30, 112, 15, fill=accent, stroke=INK, lw=8)
    rrect(ctx, 75, -246, 30, 112, 15, fill=accent, stroke=INK, lw=8)
    # 屏幕脸
    rrect(ctx, -56, -254, 112, 92, 18, fill=CREAM, stroke=INK, lw=7)
    blink = _blink(t, seed, 3.0)
    if blink: 
        stroke_line(ctx, [(-34, -210), (-16, -210)], INK, 5)
        stroke_line(ctx, [(16, -210), (34, -210)], INK, 5)
    else:
        ell(ctx, -25, -210, 10, 13, fill=INK, stroke=None, lw=0)
        ell(ctx, 25, -210, 10, 13, fill=INK, stroke=None, lw=0)
    if mood == "shock":
        ell(ctx, 0, -182, 10, 13, fill=INK, stroke=None, lw=0)
    elif mood in ("happy", "proud", "wag"):
        curve(ctx, [(-15, -184), (-6, -170), (6, -170), (15, -184)], INK, 5)
    else:
        stroke_line(ctx, [(-12, -180), (12, -180)], INK, 5)
    # 胸口指示灯
    ell(ctx, 0, -112, 12, 12, fill=GREEN if mood != "shock" else RED, stroke=INK, lw=4)
    rrect(ctx, -48, -82, 96, 22, 8, fill=body, stroke=INK, lw=5)
    ctx.restore()

def draw_owl(ctx, cx, base_y, scale, t, mood, action, seed=0.0, body=(0.72, 0.55, 0.40), accent=(0.48, 0.32, 0.20)):
    ctx.save()
    bob = math.sin(t * 2.3 + seed) * 4
    tx, rot = 0.0, 0.0
    if action == "shock":
        bob -= abs(math.sin(t * 9.5 + seed)) * 18
        tx = math.sin(t * 42 + seed) * 5
    elif action == "peek":
        tx = math.sin(t * 1.9 + seed) * 8
        rot = math.sin(t * 2.2 + seed) * 0.035
    elif action == "proud":
        bob -= abs(math.sin(t * 3.6 + seed)) * 7
    ctx.translate(cx + tx, base_y + bob)
    ctx.rotate(rot); ctx.scale(scale, scale)
    # 脚
    for px in (-38, 38):
        for k in (-12, 0, 12):
            stroke_line(ctx, [(px + k, -8), (px + k, 14)], YELLOW, 8)
    # 身体
    ell(ctx, 0, -125, 102, 132, fill=body, stroke=INK, lw=9)
    ell(ctx, 0, -104, 58, 86, fill=CREAM, stroke=None, lw=0)
    # 翅膀
    for sgn in (-1, 1):
        ctx.save(); ctx.translate(sgn * 92, -136); ctx.rotate(sgn * 0.12)
        ell(ctx, 0, 0, 28, 82, fill=accent, stroke=INK, lw=8)
        ctx.restore()
    # 耳羽
    poly(ctx, [(-88, -330), (-112, -392), (-45, -362)], fill=body, stroke=INK, lw=8)
    poly(ctx, [(88, -330), (112, -392), (45, -362)], fill=body, stroke=INK, lw=8)
    # 头
    ell(ctx, 0, -280, 106, 92, fill=body, stroke=INK, lw=9)
    # 大眼睛 / 眼镜
    blink = _blink(t, seed + 0.5, 3.2)
    for sgn in (-1, 1):
        ell(ctx, sgn * 38, -292, 38, 38, fill=CREAM, stroke=INK, lw=7)
        if blink:
            stroke_line(ctx, [(sgn * 38 - 16, -292), (sgn * 38 + 16, -292)], INK, 5)
        else:
            ell(ctx, sgn * 38, -292, 13, 15, fill=INK, stroke=None, lw=0)
            ell(ctx, sgn * 34, -297, 4, 4, fill=WHITE, stroke=None, lw=0)
        ell(ctx, sgn * 38, -292, 46, 44, fill=None, stroke=accent, lw=5, alpha=0.85)
    stroke_line(ctx, [(-12, -292), (12, -292)], accent, 5)
    # 喙
    poly(ctx, [(-14, -264), (14, -264), (0, -236)], fill=YELLOW, stroke=INK, lw=5)
    # 腮红
    ell(ctx, -74, -262, 15, 10, fill=PINK, stroke=None, lw=0, alpha=0.5)
    ell(ctx, 74, -262, 15, 10, fill=PINK, stroke=None, lw=0, alpha=0.5)
    ctx.restore()

def draw_fox(ctx, cx, base_y, scale, t, mood, action, seed=0.0, body=(0.93, 0.45, 0.24), accent=(0.66, 0.24, 0.12)):
    ctx.save()
    bob = math.sin(t * 2.5 + seed) * 4
    tx, rot = 0.0, 0.0
    if action == "shock":
        bob -= abs(math.sin(t * 9.5 + seed)) * 20
        tx = math.sin(t * 42 + seed) * 6
    elif action == "peek":
        tx = math.sin(t * 1.9 + seed) * 10
        rot = math.sin(t * 2.2 + seed) * 0.035
    elif action == "proud":
        bob -= abs(math.sin(t * 3.6 + seed)) * 7
    elif action == "wag":
        bob -= abs(math.sin(t * 6.5 + seed)) * 8
    ctx.translate(cx + tx, base_y + bob)
    ctx.rotate(rot); ctx.scale(scale, scale)
    # 大尾巴
    tail = math.sin(t * (5 if action == "wag" else 2.4) + seed) * (0.35 if action == "wag" else 0.18)
    ctx.save(); ctx.translate(54, -96); ctx.rotate(tail)
    curve(ctx, [(0, 0), (78, -8), (124, -76), (92, -154)], body, 30, outline=INK, outline_lw=17)
    curve(ctx, [(103, -120), (104, -142), (88, -152), (78, -140)], CREAM, 16, alpha=0.95)
    ctx.restore()
    # 身体
    ell(ctx, 0, -98, 90, 108, fill=body, stroke=INK, lw=9)
    ell(ctx, 0, -76, 54, 72, fill=CREAM, stroke=None, lw=0)
    # 脚
    for px in (-42, 42):
        ell(ctx, px, -10, 36, 22, fill=accent, stroke=INK, lw=8)
    # 尖耳朵
    poly(ctx, [(-94, -312), (-112, -412), (-30, -356)], fill=body, stroke=INK, lw=9)
    poly(ctx, [(94, -312), (112, -412), (30, -356)], fill=body, stroke=INK, lw=9)
    poly(ctx, [(-90, -328), (-101, -386), (-54, -354)], fill=CREAM, stroke=None, lw=0)
    poly(ctx, [(90, -328), (101, -386), (54, -354)], fill=CREAM, stroke=None, lw=0)
    # 头
    ell(ctx, 0, -256, 112, 100, fill=body, stroke=INK, lw=10)
    # 白脸颊
    ell(ctx, 0, -214, 70, 54, fill=CREAM, stroke=None, lw=0)
    ell(ctx, -48, -218, 38, 34, fill=CREAM, stroke=None, lw=0)
    ell(ctx, 48, -218, 38, 34, fill=CREAM, stroke=None, lw=0)
    # 眼睛
    blink = _blink(t, seed + 0.3, 3.0)
    _eye(ctx, -42, -274, mood, blink, side=-1)
    _eye(ctx, 42, -274, mood, blink, side=1)
    # 鼻子嘴巴
    _muzzle_mouth(ctx, 0, -228, mood, is_dog=False)
    ell(ctx, 0, -244, 8, 6, fill=INK, stroke=None, lw=0)
    ctx.restore()

def draw_shadow(ctx, x, y, rx, ry=24):
    ell(ctx, x, y, rx, ry, fill=INK, stroke=None, lw=0, alpha=0.17)

def draw_sparkles(ctx, t, action, seed=0):
    if action in ("shock", "proud", "knead", "wag"):
        for i in range(4):
            ang = t * 1.4 + i * 1.7 + seed
            sx = 270 + math.cos(ang) * (170 + i * 12)
            sy = 480 + math.sin(ang * 1.3) * 140
            s = 7 + 3 * math.sin(t * 4 + i)
            if i % 2 == 0:
                star(ctx, sx, sy, s, fill=YELLOW, stroke=INK, lw=3, rot=t * 0.5 + i)
            else:
                heart(ctx, sx, sy, s, fill=PINK, stroke=INK, lw=3, alpha=0.9)

def draw_speech_bubble(ctx, text, x, by, t, speaker_x, speaker_head_y):
    if not text:
        return
    # 弹出动画
    appear = min(1.0, max(0.0, (t - 0.35) / 0.22))
    if appear <= 0:
        return
    pop = 0.62 + 0.38 * appear + 0.10 * math.sin(min(1.0, appear) * math.pi)
    lines = wrap_cjk(text, 7, 2)
    size = 24 if len(lines) == 1 and len(text) <= 6 else 22
    maxw = 0
    for ln in lines:
        ext = text_ext(ctx, ln, size, True)
        maxw = max(maxw, ext.width)
    bw = max(108, maxw + 44)
    bh = 24 + len(lines) * size * 1.22
    bx = max(20, min(W - bw - 20, x - bw / 2))
    # 气泡贴近角色头顶，短尾巴自然衔接
    ty = speaker_head_y - 10
    by = max(314, min(by, ty - bh - 26))
    cy = by + bh * 0.45
    ctx.save()
    ctx.translate(x, cy); ctx.scale(pop, pop); ctx.translate(-x, -cy)
    base_x = max(bx + 30, min(bx + bw - 30, speaker_x))
    tri = [(base_x - 17, by + bh - 6), (base_x + 17, by + bh - 6), (speaker_x, ty)]
    poly(ctx, tri, fill=WHITE, stroke=INK, lw=7)
    rrect(ctx, bx, by, bw, bh, 18, fill=WHITE, stroke=INK, lw=8)
    # 遮住尾巴与气泡之间的描边
    src(ctx, WHITE); ctx.rectangle(base_x - 16, by + bh - 11, 33, 12); ctx.fill()
    for i, ln in enumerate(lines):
        draw_text(ctx, ln, bx + bw / 2, by + 30 + i * size * 1.2, size, fill=INK, stroke=None, lw=0)
    ctx.restore()

def draw_rain_clouds(ctx, t):
    """雨天户外把大太阳盖住，换成厚云，避免一边下雨一边晒太阳。"""
    for cx, cy, sc in [(120, 180, 1.0), (320, 140, 1.15), (470, 185, 1.08)]:
        for dx, dy, rr in [(-48, 10, 38), (-8, -6, 48), (46, 8, 36), (14, 22, 40)]:
            ell(ctx, cx + dx * sc, cy + dy * sc, rr * sc, rr * 0.72 * sc,
                fill=(0.72, 0.80, 0.88), stroke=INK, lw=5)

def draw_rain_fx(ctx, t):
    """背景层雨丝 + 地面小水洼，人物始终画在雨幕之上，保持画面清楚。"""
    src(ctx, (0.50, 0.74, 0.96), 0.72)
    ctx.set_line_width(5)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for i in range(32):
        x = (i * 53 + t * 210) % (W + 100) - 50
        y = 170 + ((i * 97 + t * 330) % 540)
        ctx.move_to(x, y)
        ctx.line_to(x - 10, y + 26)
        ctx.stroke()
    for px, py, rx, ry in [(85, 818, 54, 13), (440, 845, 62, 14), (262, 878, 44, 10)]:
        ell(ctx, px, py, rx, ry, fill=(0.60, 0.82, 0.96), stroke=None, lw=0, alpha=0.35)
    for i in range(8):
        rr = 7 + (t * 34 + i * 17) % 16
        ell(ctx, 90 + (i * 61) % 360, 818 + (i % 3) * 18, rr, rr * 0.38, fill=None, stroke=(0.85, 0.94, 1.0), lw=3, alpha=0.65)

def draw_rain_front(ctx, t):
    """前景雨丝：从角色前面划过，增强下雨的纵深和动感。"""
    src(ctx, (0.90, 0.97, 1.0), 0.78)
    ctx.set_line_width(6)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for i in range(16):
        x = ((i * 97 + t * 430) % (W + 180)) - 90
        y = 250 + ((i * 83 + t * 640) % 640)
        ctx.move_to(x, y)
        ctx.line_to(x - 14, y + 46)
        ctx.stroke()

def draw_window_rain(ctx, t):
    """室内场景只在窗户玻璃上画雨痕，不在屋里下暴雨。"""
    ctx.save()
    ctx.rectangle(46, 238, 144, 132); ctx.clip()
    src(ctx, (0.55, 0.78, 0.96), 0.85)
    ctx.set_line_width(4)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for i in range(9):
        x = 52 + (i * 19 + t * 14) % 132
        y = 244 + ((i * 37 + t * 130) % 120)
        ctx.move_to(x, y)
        ctx.line_to(x - 5, y + 18)
        ctx.stroke()
    for i in range(5):
        x = 58 + i * 26
        rr = 3 + (t * 18 + i * 5) % 4
        ell(ctx, x, 360, rr, rr * 0.7, fill=(0.75, 0.90, 1.0), stroke=None, lw=0, alpha=0.8)
    ctx.restore()

def draw_action_fx(ctx, action, chars, base_y, t):
    for kind, x, sc, seed in chars:
        hy = base_y - (340 if kind == "cat" else 322) * sc
        if action == "shock":
            for j in range(3):
                ang = -2.25 + j * 0.72
                r0, r1 = 50 * sc, (68 + 7 * math.sin(t * 11 + j)) * sc
                stroke_line(ctx, [(x + math.cos(ang) * r0, hy + math.sin(ang) * r0),
                                  (x + math.cos(ang) * r1, hy + math.sin(ang) * r1)], YELLOW, 6, 0.95)
            draw_text(ctx, "!", x + 58 * sc, hy + 2, 42, fill=YELLOW, stroke=INK, lw=9)
        elif action == "peek":
            draw_text(ctx, "?", x + 54 * sc, hy - 8 + 4 * math.sin(t * 3), 40, fill=YELLOW, stroke=INK, lw=9)
        elif action == "proud":
            star(ctx, x + 66 * sc, hy - 4 + 4 * math.sin(t * 4), 14, fill=YELLOW, stroke=INK, lw=4, rot=t * 2.2)
        elif action == "wag":
            heart(ctx, x - 58 * sc, hy + 20 + 6 * math.sin(t * 5 + seed), 10, fill=PINK, stroke=INK, lw=3, alpha=0.92)

def draw_wet_fx(ctx, chars, base_y, t):
    """淋湿效果：头顶滴落水珠 + 发抖线 + 脚下小水滩。"""
    for kind, x, sc, seed in chars:
        hy = base_y - (342 if kind == "cat" else 326) * sc
        # 湿漉漉的冷色水光叠在胸口与脸颊上
        ell(ctx, x, base_y - 148 * sc, 72 * sc, 60 * sc, fill=(0.58, 0.84, 1.0), stroke=None, lw=0, alpha=0.18)
        ell(ctx, x, hy + 74 * sc, 46 * sc, 34 * sc, fill=(0.62, 0.87, 1.0), stroke=None, lw=0, alpha=0.16)
        for j in range(6):
            phase = (t * 1.7 + j * 0.27 + seed * 0.11) % 1.0
            dx = (-62 + j * 42 + math.sin(t * 3 + j) * 7) * sc
            dy = 6 - phase * 86
            dd = 11 * (1 - phase * 0.3)
            ell(ctx, x + dx, hy + dy, dd * 0.68, dd, fill=(0.55, 0.80, 0.98), stroke=INK, lw=3, alpha=0.92)
        for sgn in (-1, 1):
            for k in range(2):
                ox = sgn * (128 + 9 * k) * sc + math.sin(t * 19 + k) * 4
                stroke_line(ctx, [(x + ox, base_y - 175 * sc - k * 34), (x + ox + sgn * 13, base_y - 153 * sc - k * 34)],
                            (0.55, 0.80, 0.98), 4, 0.85)
        ell(ctx, x, base_y + 14, 96 * sc, 17 * sc, fill=(0.55, 0.82, 0.98), stroke=None, lw=0, alpha=0.30)

def draw_slipper_prop(ctx, t):
    """门口叼着的蓝色拖鞋（雨鞋）。"""
    ctx.save()
    ctx.translate(352 + 8 * math.sin(t * 3.2), 712 + 4 * math.sin(t * 6))
    ctx.rotate(-0.24 + 0.07 * math.sin(t * 3.2))
    ell(ctx, 6, 26, 78, 16, fill=INK, stroke=None, lw=0, alpha=0.14)
    rrect(ctx, -70, -30, 140, 62, 28, fill=(0.55, 0.80, 0.95), stroke=INK, lw=8)
    rrect(ctx, -50, -20, 70, 42, 17, fill=(0.78, 0.92, 1.0), stroke=INK, lw=5)
    curve(ctx, [(0, -24), (24, -40), (52, -24), (40, -4)], (0.98, 0.72, 0.55), 10, outline=INK, outline_lw=6)
    stroke_line(ctx, [(-88, 8), (-116, 16)], INK, 5, 0.45)
    stroke_line(ctx, [(-84, -14), (-108, -10)], INK, 5, 0.45)
    ctx.restore()

def draw_blanket_over(ctx, chars, base_y, t):
    """把两小只裹进珊瑚色格子小毯子，只露出脑袋。"""
    cx = W / 2
    top = base_y - 124
    w, h = 440, 178
    rrect(ctx, cx - w / 2, top, w, h, 44, fill=(0.96, 0.72, 0.62), stroke=INK, lw=9)
    for gx in range(int(cx - w / 2 + 42), int(cx + w / 2 - 20), 58):
        stroke_line(ctx, [(gx, top + 12), (gx, top + h - 12)], (1.0, 0.88, 0.80), 6, 0.82)
    for gy in (top + 58, top + 116):
        stroke_line(ctx, [(cx - w / 2 + 16, gy), (cx + w / 2 - 16, gy)], (1.0, 0.88, 0.80), 6, 0.82)
    rrect(ctx, cx - w / 2 + 10, top + 2, w - 20, 40, 20, fill=(1.0, 0.90, 0.84), stroke=INK, lw=6)
    # 右边露一个小被角
    curve(ctx, [(cx + w / 2 - 22, top + 44), (cx + w / 2 + 10, top + 56), (cx + w / 2 + 22, top + 86), (cx + w / 2 + 10, top + 120)], (0.96, 0.72, 0.62), 18, outline=INK, outline_lw=8)

# ---------------------------------------------------------------- 非宠物风格的专属画面（科技拆解 / 账本图解 / 电影感）
def _draw_chrome(ctx, scene, idx, total, t, dur):
    text = scene.get("text") or ""
    sub = scene.get("sub") or ""
    label_text = SPEC.get("series") or (LEAD_CHAR.get("name") or "主角") + "的小剧场"
    label_w = min(W - 44, max(170, text_ext(ctx, label_text, 16, True).width + 78))
    rrect(ctx, 24, 28, label_w, 34, 17, fill=INK, stroke=(YELLOW if FORMAT == "cinema" else None), lw=(2 if FORMAT == "cinema" else 0), alpha=0.92)
    star(ctx, 45, 45, 7, fill=CREAM, stroke=None, lw=0, rot=0.2)
    draw_text(ctx, label_text, 64, 51, 16, fill=CREAM, stroke=None, lw=0, align="left")
    if len(text) <= 6:
        title_lines, size = [text], 58
    elif len(text) <= 9:
        title_lines, size = [text], 52
    elif len(text) <= 18:
        half = (len(text) + 1) // 2
        title_lines = [text[:half], text[half:]]
        size = 50 if len(text) <= 14 else 46
    else:
        title_lines = wrap_cjk(text, 9, 2)
        size = 44
    pop = 1.0 + 0.08 * max(0.0, 1.0 - t / 0.22)
    y0 = 132 if len(title_lines) == 1 else 114
    end_y = draw_multiline(ctx, title_lines, W / 2, y0, size, fill=YELLOW, stroke=INK, lw=13, line_h=1.08, pop=pop)
    if sub:
        sub_lines = wrap_cjk(sub, 18, 2)
        sy = min(end_y + 4, 232)
        bh = 13 + len(sub_lines) * 24
        maxw = max(text_ext(ctx, ln, 20, True).width for ln in sub_lines)
        bw = min(W - 44, max(160, maxw + 46))
        rrect(ctx, W / 2 - bw / 2, sy, bw, bh, 15, fill=INK, stroke=None, lw=0, alpha=0.86)
        for i, ln in enumerate(sub_lines):
            draw_text(ctx, ln, W / 2, sy + 24 + i * 24, 20, fill=CREAM, stroke=None, lw=0)
    dots_y = 906
    start_x = W / 2 - (total - 1) * 13
    for i in range(total):
        if i == idx:
            rrect(ctx, start_x + i * 26 - 12, dots_y - 6, 24, 12, 6, fill=CREAM, stroke=INK, lw=5)
        else:
            ell(ctx, start_x + i * 26, dots_y, 5, 5, fill=CREAM, stroke=INK, lw=4, alpha=0.76)
    fade = 0.0
    if t < 0.16:
        fade = 1.0 - t / 0.16
    elif t > dur - 0.14:
        fade = (t - (dur - 0.14)) / 0.14
    if fade > 0.001:
        src(ctx, (0.96, 0.96, 0.93) if FORMAT != "cinema" else (0.05, 0.07, 0.14), min(1.0, fade)); ctx.paint()


def _draw_annotation(ctx, text, cx, cy, accent, paper=None, ink=None, w=320, text_size=20):
    if not text:
        return
    paper = paper or CREAM
    ink = ink or INK
    lines = wrap_cjk(text, 9, 2)
    h = 24 + len(lines) * 27
    rrect(ctx, cx - w / 2 + 5, cy - h / 2 + 6, w, h, 16, fill=(0.05, 0.08, 0.14), stroke=None, lw=0, alpha=0.18)
    rrect(ctx, cx - w / 2, cy - h / 2, w, h, 16, fill=paper, stroke=ink, lw=5)
    rrect(ctx, cx - w / 2, cy - h / 2, 16, h, 8, fill=accent, stroke=None, lw=0)
    for i, ln in enumerate(lines):
        draw_text(ctx, ln, cx + 6, cy - h / 2 + 30 + i * 27, text_size, fill=ink, stroke=None, lw=0)


def _draw_tech_scene(ctx, scene, t, idx, total, dur):
    text = scene.get("text") or ""
    bubble = scene.get("bubble") or ""
    combo = f"{SPEC.get('title', '')} {text} {scene.get('sub', '')} {bubble}"
    g = cairo.LinearGradient(0, 0, 0, H)
    g.add_color_stop_rgb(0.0, 0.91, 0.97, 1.0)
    g.add_color_stop_rgb(0.62, 0.83, 0.94, 0.99)
    g.add_color_stop_rgb(1.0, 0.18, 0.30, 0.45)
    ctx.set_source(g); ctx.paint()
    # 蓝图网格
    src(ctx, (0.20, 0.48, 0.72), 0.12); ctx.set_line_width(2)
    for x in range(0, W + 1, 54):
        ctx.move_to(x, 0); ctx.line_to(x, 700); ctx.stroke()
    for y in range(0, 701, 54):
        ctx.move_to(0, y); ctx.line_to(W, y); ctx.stroke()
    # 设备背后的蓝色光晕
    for rr, aa in [(205, 0.08), (150, 0.10), (100, 0.12)]:
        ell(ctx, 270, 470, rr, rr, fill=(0.45, 0.86, 1.0), stroke=None, lw=0, alpha=aa)
    # 台面
    rrect(ctx, 28, 654, 484, 30, 12, fill=(0.22, 0.37, 0.52), stroke=INK, lw=6)
    rrect(ctx, 60, 684, 420, 220, 0, fill=(0.16, 0.27, 0.40), stroke=None, lw=0)
    device = "router" if any(k in combo for k in ("路由", "断网", "WiFi", "Wi-Fi", "网速", "信号", "wifi")) else ("phone" if any(k in combo for k in ("手机", "电池", "充电", "电量", "100")) else "laptop")
    accent = (0.12, 0.42, 0.70)
    cyan = (0.24, 0.82, 0.94)
    if device == "laptop":
        rrect(ctx, 104, 352, 326, 216, 18, fill=(0.16, 0.21, 0.30), stroke=INK, lw=8)
        rrect(ctx, 122, 370, 290, 170, 10, fill=(0.07, 0.14, 0.24), stroke=accent, lw=4)
        # 代码/更新界面
        for i, ww in enumerate((110, 180, 80, 150, 60)):
            xx = 142 + (idx * 13 + i * 17) % 16
            stroke_line(ctx, [(xx, 398 + i * 25), (xx + ww, 398 + i * 25)], cyan if i != 1 else (1.0, 0.86, 0.36), 7, 0.86)
        bar_w = 230
        rrect(ctx, 142, 508, bar_w, 14, 7, fill=(0.18, 0.28, 0.40), stroke=None, lw=0)
        prog = 0.25 + 0.55 * (0.5 + 0.5 * math.sin(t * 1.6 + idx))
        rrect(ctx, 142, 508, max(24, bar_w * prog), 14, 7, fill=cyan, stroke=None, lw=0)
        rrect(ctx, 92, 566, 350, 20, 8, fill=(0.42, 0.54, 0.66), stroke=INK, lw=6)
        stroke_line(ctx, [(150, 576), (384, 576)], (0.72, 0.82, 0.90), 4, 0.8)
        # 连接线到 NAS 小方块
        rrect(ctx, 388, 600, 96, 54, 10, fill=(0.24, 0.36, 0.48), stroke=INK, lw=6)
        for k in range(3):
            ell(ctx, 404 + k * 24, 627, 6, 6, fill=(0.35, 0.95, 0.62) if (int(t * 2.2 + k + idx) % 3 != 0) else (0.95, 0.42, 0.36), stroke=INK, lw=3)
        stroke_line(ctx, [(330, 586), (366, 600), (388, 618)], accent, 4, 0.75)
    elif device == "router":
        # 四根天线
        for ax, ang in [(160, -0.25), (216, -0.08), (324, 0.08), (380, 0.25)]:
            ctx.save(); ctx.translate(ax, 455); ctx.rotate(ang)
            stroke_line(ctx, [(0, 0), (0, -150)], INK, 11)
            stroke_line(ctx, [(0, 0), (0, -150)], (0.50, 0.64, 0.78), 5)
            ell(ctx, 0, -150, 8, 8, fill=cyan, stroke=INK, lw=3)
            ctx.restore()
        # Wi-Fi 信号弧
        for k, rr in enumerate((80, 120, 160)):
            ctx.new_path(); ctx.arc(270, 450, rr + 4 * math.sin(t * 2 + k), math.pi * 1.12, math.pi * 1.88)
            src(ctx, cyan, 0.55 - k * 0.12); ctx.set_line_width(7); ctx.stroke()
        rrect(ctx, 104, 452, 332, 160, 28, fill=(0.26, 0.39, 0.54), stroke=INK, lw=9)
        rrect(ctx, 126, 474, 288, 58, 14, fill=(0.12, 0.20, 0.30), stroke=accent, lw=4)
        draw_text(ctx, "ROUTER", 270, 510, 24, fill=cyan, stroke=None, lw=0)
        for k in range(5):
            on = (int(t * 3 + k + idx) % 4 != 0)
            col = (0.35, 0.95, 0.62) if k < 3 else ((0.95, 0.42, 0.36) if k == 3 else (1.0, 0.84, 0.36))
            ell(ctx, 158 + k * 56, 574, 11, 11, fill=col if on else (0.30, 0.40, 0.50), stroke=INK, lw=4)
        # 散热气浪
        for k in range(3):
            ph = (t * 0.9 + k * 0.33) % 1.0
            curve(ctx, [(215 + k * 55, 446), (225 + k * 55, 420 - ph * 30), (205 + k * 55, 398 - ph * 30), (215 + k * 55, 372 - ph * 40)], (1.0, 0.78, 0.58), 5, alpha=0.5 * (1 - ph))
    else:
        # 手机 + 电池 + 温度
        rrect(ctx, 186, 306, 170, 340, 30, fill=(0.14, 0.19, 0.28), stroke=INK, lw=9)
        rrect(ctx, 202, 322, 138, 294, 20, fill=(0.93, 0.98, 1.0), stroke=accent, lw=4)
        rrect(ctx, 232, 332, 78, 12, 6, fill=INK, stroke=None, lw=0)
        # 电池图标
        rrect(ctx, 220, 388, 88, 128, 14, fill=None, stroke=INK, lw=8)
        rrect(ctx, 250, 374, 28, 16, 5, fill=INK, stroke=None, lw=0)
        level = 0.45 + 0.25 * (0.5 + 0.5 * math.sin(t * 1.3 + idx))
        rrect(ctx, 232, 400 + 104 * (1 - level), 64, 104 * level, 8, fill=(0.25, 0.82, 0.92), stroke=None, lw=0)
        poly(ctx, [(286, 430), (258, 474), (280, 474), (266, 512), (300, 458), (278, 458)], fill=(1.0, 0.82, 0.30), stroke=INK, lw=4)
        # 热量波纹
        for k in range(3):
            ph = (t * 1.1 + k * 0.33) % 1.0
            stroke_line(ctx, [(370 + k * 14, 560), (384 + k * 14, 520 - ph * 30)], (0.95, 0.42, 0.36), 7, 0.7 * (1 - ph))
        stroke_line(ctx, [(330, 540), (360, 545)], (0.95, 0.42, 0.36), 5, 0.4)
        ell(ctx, 270, 664, 120, 12, fill=(0.05, 0.12, 0.22), stroke=None, lw=0, alpha=0.22)
        # 参数小标签
        rrect(ctx, 54, 588, 122, 42, 12, fill=CREAM, stroke=accent, lw=4)
        draw_text(ctx, "电源管理", 115, 616, 19, fill=INK, stroke=None, lw=0)
    _draw_annotation(ctx, bubble, 270, 758, accent, paper=(0.95, 0.99, 1.0), ink=INK, w=330, text_size=21)
    _draw_chrome(ctx, scene, idx, total, t, dur)


def _draw_ledger_scene(ctx, scene, t, idx, total, dur):
    text = scene.get("text") or ""
    bubble = scene.get("bubble") or ""
    combo = f"{SPEC.get('title', '')} {text} {scene.get('sub', '')} {bubble}"
    src(ctx, (0.98, 0.94, 0.82)); ctx.paint()
    # 方格账纸底纹
    src(ctx, (0.72, 0.56, 0.36), 0.16); ctx.set_line_width(2)
    for y in range(150, 900, 38):
        ctx.move_to(0, y); ctx.line_to(W, y); ctx.stroke()
    src(ctx, (0.80, 0.28, 0.22), 0.28); ctx.set_line_width(3)
    ctx.move_to(54, 150); ctx.line_to(54, 880); ctx.stroke()
    # 主账本纸张
    rrect(ctx, 64, 300, 430, 372, 16, fill=(0.35, 0.24, 0.14), stroke=None, lw=0, alpha=0.18)
    rrect(ctx, 56, 292, 430, 372, 16, fill=(1.0, 0.98, 0.91), stroke=INK, lw=7)
    # 红色账头线与横线
    src(ctx, (0.78, 0.25, 0.20), 0.7); ctx.set_line_width(4)
    ctx.move_to(82, 354); ctx.line_to(460, 354); ctx.stroke()
    src(ctx, (0.55, 0.42, 0.28), 0.25); ctx.set_line_width(2)
    for yy in (392, 430, 468, 506, 544, 582):
        ctx.move_to(82, yy); ctx.line_to(460, yy); ctx.stroke()
    # 账本左侧装订孔
    for yy in (330, 470, 610):
        ell(ctx, 76, yy, 7, 7, fill=(0.55, 0.40, 0.26), stroke=INK, lw=3)
    # 关键小标题
    draw_text(ctx, "账 本", 112, 334, 23, fill=(0.55, 0.22, 0.16), stroke=None, lw=0, align="left")
    if any(k in combo for k in ("会员", "订阅", "续费")):
        # 订阅卡片 + 循环箭头 + 开关
        rrect(ctx, 100, 376, 200, 126, 12, fill=(0.98, 0.86, 0.64), stroke=INK, lw=5)
        draw_text(ctx, "自动续费", 200, 414, 23, fill=INK, stroke=None, lw=0)
        for i, ww in enumerate((128, 86, 112)):
            stroke_line(ctx, [(120, 444 + i * 17), (120 + ww, 444 + i * 17)], (0.55, 0.40, 0.25), 5, 0.65)
        # 循环箭头
        ctx.new_path(); ctx.arc(384, 438, 52, 0.3, math.pi * 1.55)
        src(ctx, (0.72, 0.30, 0.18)); ctx.set_line_width(8); ctx.stroke()
        poly(ctx, [(398, 388), (420, 414), (392, 418)], fill=(0.72, 0.30, 0.18), stroke=None, lw=0)
        # 开关
        rrect(ctx, 334, 532, 108, 46, 23, fill=(0.35, 0.62, 0.42), stroke=INK, lw=5)
        ell(ctx, 420, 555, 17, 17, fill=CREAM, stroke=INK, lw=4)
        draw_text(ctx, "取消", 366, 562, 17, fill=CREAM, stroke=None, lw=0)
        # 小票
        poly(ctx, [(92, 618), (240, 618), (240, 650), (225, 642), (210, 650), (195, 642), (180, 650), (165, 642), (150, 650), (135, 642), (120, 650), (105, 642), (92, 650)], fill=CREAM, stroke=INK, lw=4)
        stroke_line(ctx, [(112, 596), (218, 596)], (0.55, 0.40, 0.25), 5, 0.55)
    elif any(k in combo for k in ("外卖", "配送", "打包", "运费")):
        # 配送路线图 + 费用拆分条
        rrect(ctx, 96, 372, 190, 136, 12, fill=(0.95, 0.87, 0.70), stroke=INK, lw=5)
        ell(ctx, 130, 416, 10, 10, fill=(0.72, 0.30, 0.18), stroke=INK, lw=3)
        ell(ctx, 252, 466, 10, 10, fill=(0.20, 0.48, 0.55), stroke=INK, lw=3)
        ctx.save(); ctx.set_dash([8, 8]); ctx.move_to(130, 416); ctx.curve_to(180, 396, 190, 486, 252, 466); src(ctx, INK); ctx.set_line_width(4); ctx.stroke(); ctx.restore()
        poly(ctx, [(160, 445), (148, 432), (160, 432), (172, 432)], fill=(0.72, 0.30, 0.18), stroke=None, lw=0)
        # 三条费用条
        for i, (label, ww, col) in enumerate((("路费", 145, (0.72, 0.30, 0.18)), ("时段", 95, (0.92, 0.60, 0.22)), ("打包", 68, (0.42, 0.58, 0.44)))):
            draw_text(ctx, label, 318, 404 + i * 52, 19, fill=INK, stroke=None, lw=0, align="left")
            rrect(ctx, 372, 386 + i * 52, 96, 20, 10, fill=(0.86, 0.80, 0.68), stroke=None, lw=0)
            rrect(ctx, 372, 386 + i * 52, max(18, ww * 0.76), 20, 10, fill=col, stroke=INK, lw=3)
        draw_text(ctx, "先看明细", 250, 570, 22, fill=(0.55, 0.22, 0.16), stroke=None, lw=0)
    else:
        # 三栏对比卡：按话题切换标签
        if any(k in combo for k in ("房租", "租房", "涨租", "搬家", "租")):
            cols = [("房租", 0.72, 0.30, 0.18), ("通勤", 0.90, 0.60, 0.22), ("搬家", 0.36, 0.52, 0.42)]
        elif any(k in combo for k in ("满减", "凑单", "优惠", "折扣", "促销")):
            cols = [("原价", 0.72, 0.30, 0.18), ("凑单", 0.90, 0.60, 0.22), ("实付", 0.36, 0.52, 0.42)]
        elif any(k in combo for k in ("工资", "到手", "社保", "公积金", "个税")):
            cols = [("应发", 0.72, 0.30, 0.18), ("扣除", 0.90, 0.60, 0.22), ("到手", 0.36, 0.52, 0.42)]
        elif any(k in combo for k in ("便宜", "划算", "性价比", "单价", "寿命")):
            cols = [("单价", 0.72, 0.30, 0.18), ("频率", 0.90, 0.60, 0.22), ("寿命", 0.36, 0.52, 0.42)]
        else:
            cols = [("项目", 0.72, 0.30, 0.18), ("成本", 0.90, 0.60, 0.22), ("结余", 0.36, 0.52, 0.42)]
        for i, (label, rr, gg, bb) in enumerate(cols):
            x = 92 + i * 128
            rrect(ctx, x, 390 + (i % 2) * 14, 108, 158, 12, fill=(0.99, 0.94, 0.82), stroke=INK, lw=5)
            rrect(ctx, x + 12, 404 + (i % 2) * 14, 84, 28, 8, fill=(rr, gg, bb), stroke=INK, lw=3)
            draw_text(ctx, label, x + 54, 424 + (i % 2) * 14, 18, fill=CREAM, stroke=None, lw=0)
            for j in range(3):
                stroke_line(ctx, [(x + 18, 462 + j * 24 + (i % 2) * 14), (x + 90, 462 + j * 24 + (i % 2) * 14)], (0.45, 0.33, 0.22), 4, 0.55)
        draw_text(ctx, "先算账，再决定", 250, 600, 22, fill=(0.55, 0.22, 0.16), stroke=None, lw=0)
    # 计算器
    rrect(ctx, 392, 566, 104, 138, 14, fill=(0.40, 0.48, 0.46), stroke=INK, lw=7)
    rrect(ctx, 406, 580, 76, 28, 6, fill=(0.82, 0.90, 0.82), stroke=INK, lw=4)
    for ry in range(2):
        for rx in range(3):
            ell(ctx, 424 + rx * 26, 638 + ry * 28, 9, 9, fill=(0.94, 0.90, 0.78), stroke=INK, lw=3)
    # 金币堆
    for k in range(4):
        sway = 3 * math.sin(t * 3 + k + idx)
        ell(ctx, 92 + (k % 2) * 17 + sway, 744 - k * 15, 30, 12, fill=(1.0, 0.78, 0.30), stroke=INK, lw=5)
        ell(ctx, 92 + (k % 2) * 17 + sway, 741 - k * 15, 20, 6, fill=None, stroke=(0.70, 0.45, 0.12), lw=3)
    # 便利贴批注
    nw, nh = 400, 86
    ctx.save(); ctx.translate(W / 2, 786); ctx.rotate(-0.025)
    rrect(ctx, -nw / 2 + 5, -nh / 2 + 6, nw, nh, 8, fill=(0.15, 0.10, 0.05), stroke=None, lw=0, alpha=0.18)
    rrect(ctx, -nw / 2, -nh / 2, nw, nh, 8, fill=YELLOW, stroke=INK, lw=5)
    poly(ctx, [(nw / 2 - 30, -nh / 2), (nw / 2, -nh / 2), (nw / 2, -nh / 2 + 30)], fill=(1.0, 0.90, 0.60), stroke=INK, lw=3)
    lines = wrap_cjk(bubble, 12, 2)
    for i, ln in enumerate(lines):
        draw_text(ctx, ln, 0, -8 + i * 26 + (len(lines) == 1) * 10, 20, fill=INK, stroke=None, lw=0)
    ctx.restore()
    _draw_chrome(ctx, scene, idx, total, t, dur)


def _draw_cinema_scene(ctx, scene, t, idx, total, dur):
    text = scene.get("text") or ""
    bubble = scene.get("bubble") or ""
    combo = f"{SPEC.get('title', '')} {text} {scene.get('sub', '')} {bubble}"
    g = cairo.LinearGradient(0, 0, 0, H)
    g.add_color_stop_rgb(0.0, 0.055, 0.075, 0.16)
    g.add_color_stop_rgb(0.55, 0.10, 0.13, 0.25)
    g.add_color_stop_rgb(1.0, 0.05, 0.06, 0.12)
    ctx.set_source(g); ctx.paint()
    # 星点 / 灰尘
    for i in range(22):
        sx = (i * 97 + idx * 41 + 23) % W
        sy = 250 + (i * 53 + idx * 17) % 520
        aa = 0.18 + 0.15 * math.sin(t * 1.5 + i)
        ell(ctx, sx, sy, 2.2, 2.2, fill=CREAM, stroke=None, lw=0, alpha=max(0.05, aa))
    if any(k in combo for k in ("书", "阅读", "读到", "折角", "书页", "段落", "读完", "最后一页", "结尾", "合上", "结局")):
        # 书页与暖灯
        for rr, aa in [(210, 0.06), (150, 0.08), (95, 0.10)]:
            ell(ctx, 270, 470, rr, rr, fill=(1.0, 0.82, 0.52), stroke=None, lw=0, alpha=aa)
        # 台灯光锥
        poly(ctx, [(80, 285), (460, 285), (380, 690), (160, 690)], fill=(1.0, 0.84, 0.55), stroke=None, lw=0, alpha=0.10)
        # 书页（展开）
        ctx.save(); ctx.translate(270, 532)
        poly(ctx, [(-220, 95), (-28, 70), (-28, -88), (-220, -58)], fill=(1.0, 0.97, 0.89), stroke=INK, lw=7)
        poly(ctx, [(28, 70), (220, 95), (220, -58), (28, -88)], fill=(0.98, 0.94, 0.84), stroke=INK, lw=7)
        stroke_line(ctx, [(0, -92), (0, 88)], INK, 6)
        for side in (-1, 1):
            for k in range(6):
                yy = -52 + k * 22
                xx0 = side * 42
                xx1 = side * (198 - (k % 3) * 10)
                stroke_line(ctx, [(xx0, yy - side * 2), (xx1, yy + 8)], (0.35, 0.25, 0.16), 4, 0.55)
        # 折角
        poly(ctx, [(220, -58), (172, -64), (216, -18)], fill=(1.0, 0.78, 0.42), stroke=INK, lw=5)
        ctx.restore()
        # 漂浮的引号 / 光点
        for k in range(3):
            draw_text(ctx, "“", 95 + k * 150, 360 + 16 * math.sin(t * 1.4 + k), 54, fill=(1.0, 0.84, 0.52), stroke=None, lw=0, alpha=0.35)
    elif any(k in combo for k in ("演出", "演唱会", "音乐节", "livehouse", "舞台", "现场", "音乐")):
        # 舞台灯光 + 音箱 + 漂浮音符
        beams = [(96, (0.95, 0.45, 0.72)), (270, (0.30, 0.82, 0.95)), (444, (1.0, 0.76, 0.36))]
        for i, (lx, col) in enumerate(beams):
            sway = 34 * math.sin(t * 0.9 + i * 1.4 + idx)
            poly(ctx, [(lx - 20, 330), (lx + 20, 330), (lx + sway + 120, 690), (lx + sway - 120, 690)], fill=col, stroke=None, lw=0, alpha=0.11 + 0.04 * math.sin(t * 2 + i))
            ell(ctx, lx, 320, 22, 22, fill=(1.0, 0.96, 0.84), stroke=INK, lw=5)
            stroke_line(ctx, [(lx, 330), (lx, 372)], (0.45, 0.50, 0.62), 7)
        # 舞台
        rrect(ctx, 24, 630, 492, 58, 18, fill=(0.16, 0.13, 0.25), stroke=INK, lw=6)
        for k in range(9):
            ell(ctx, 58 + k * 53, 626, 10 + 3 * math.sin(t * 4 + k + idx), 8, fill=(1.0, 0.82, 0.45), stroke=None, lw=0, alpha=0.55)
        # 两侧音箱
        for sx in (48, 418):
            rrect(ctx, sx, 548, 74, 138, 12, fill=(0.10, 0.10, 0.17), stroke=INK, lw=6)
            for cy in (588, 640):
                ell(ctx, sx + 37, cy, 21, 21, fill=(0.20, 0.22, 0.32), stroke=(0.48, 0.52, 0.66), lw=4)
                ell(ctx, sx + 37, cy, 8, 8, fill=(0.82, 0.84, 0.92), stroke=None, lw=0)
        # 漂浮音符
        for k in range(4):
            nx = 150 + k * 82 + 14 * math.sin(t * 1.7 + k)
            ny = 470 - 22 * math.sin(t * 1.2 + k * 0.9 + idx)
            ell(ctx, nx, ny, 12, 9, fill=(1.0, 0.86, 0.52), stroke=INK, lw=4, rot=-0.3)
            stroke_line(ctx, [(nx + 10, ny - 2), (nx + 10, ny - 38)], (1.0, 0.86, 0.52), 5)
            stroke_line(ctx, [(nx + 10, ny - 38), (nx + 28, ny - 32)], (1.0, 0.86, 0.52), 5)
        # 观众剪影
        for i in range(8):
            bob = 4 * math.sin(t * 2.4 + i + idx)
            ell(ctx, 36 + i * 68, 744 + bob, 25, 29, fill=(0.045, 0.055, 0.12), stroke=(0.16, 0.18, 0.30), lw=3)
            rrect(ctx, 2 + i * 68, 766 + bob, 68, 70, 22, fill=(0.045, 0.055, 0.12), stroke=(0.16, 0.18, 0.30), lw=3)
    elif any(k in combo for k in ("球", "比赛", "球赛", "足球", "篮球", "冠军")):
        # 夜间球场 + 探照灯
        for lx in (100, 440):
            stroke_line(ctx, [(lx, 360), (lx, 270)], (0.55, 0.62, 0.75), 8)
            poly(ctx, [(lx - 46, 260), (lx + 46, 260), (lx + 66, 130), (lx - 66, 130)], fill=(0.92, 0.95, 1.0), stroke=INK, lw=6)
            poly(ctx, [(lx - 40, 256), (lx + 40, 256), (lx + 130 + (90 if lx < 270 else -90), 700), (lx - 120 + (90 if lx < 270 else -90), 700)], fill=(0.86, 0.93, 1.0), stroke=None, lw=0, alpha=0.07)
        # 看台剪影
        rrect(ctx, 0, 430, W, 150, 0, fill=(0.08, 0.11, 0.20), stroke=None, lw=0)
        for i in range(14):
            ell(ctx, 30 + i * 39, 432 + (i % 2) * 10, 14, 17, fill=(0.04, 0.06, 0.12), stroke=None, lw=0)
        # 球场
        ell(ctx, 270, 690, 300, 130, fill=(0.16, 0.37, 0.28), stroke=INK, lw=6)
        for rr in (250, 185, 95):
            ell(ctx, 270, 690, rr, rr * 0.38, fill=None, stroke=(0.78, 0.90, 0.82), lw=4, alpha=0.55)
        # 足球飞行轨迹
        px = 130 + 280 * (0.5 + 0.5 * math.sin(t * 1.8 + idx))
        py = 590 - 150 * abs(math.sin(t * 1.4 + idx))
        ell(ctx, px, py, 24, 24, fill=(1.0, 0.98, 0.94), stroke=INK, lw=6)
        poly(ctx, [(px, py - 10), (px + 10, py + 4), (px - 4, py + 10)], fill=INK, stroke=None, lw=0)
        ctx.save(); ctx.set_dash([6, 10]); ctx.move_to(100, 640); ctx.curve_to(170, 420, 320, 430, px, py); src(ctx, (1.0, 0.84, 0.52), 0.5); ctx.set_line_width(4); ctx.stroke(); ctx.restore()
    else:
        # 影院：银幕 + 放映光束 + 座椅剪影
        poly(ctx, [(0, 760), (540, 760), (450, 290), (90, 290)], fill=(0.86, 0.92, 1.0), stroke=None, lw=0, alpha=0.06)
        # 银幕
        rrect(ctx, 54, 278, 432, 272, 10, fill=(0.94, 0.96, 1.0), stroke=INK, lw=8)
        rrect(ctx, 66, 290, 408, 248, 5, fill=(0.17, 0.21, 0.34), stroke=None, lw=0)
        # 银幕里的抽象长镜头：远山/人影/光晕
        for rr, aa in [(160, 0.10), (105, 0.14)]:
            ell(ctx, 270, 408, rr, rr * 0.62, fill=(1.0, 0.80, 0.48), stroke=None, lw=0, alpha=aa)
        poly(ctx, [(66, 538), (160, 444), (245, 500), (330, 410), (474, 538)], fill=(0.28, 0.36, 0.52), stroke=None, lw=0)
        ell(ctx, 312, 436, 22, 22, fill=(1.0, 0.86, 0.55), stroke=None, lw=0, alpha=0.8)
        # 放映机光束与飘动颗粒
        poly(ctx, [(8, 690), (22, 650), (128, 300), (54, 290)], fill=(1.0, 0.92, 0.72), stroke=None, lw=0, alpha=0.10)
        for i in range(7):
            ph = (t * 0.35 + i * 0.17 + idx * 0.09) % 1.0
            ell(ctx, 50 + ph * 180, 520 - ph * 150 + 12 * math.sin(i), 4, 4, fill=(1.0, 0.90, 0.62), stroke=None, lw=0, alpha=0.5 * (1 - ph))
        # 座椅剪影
        for i in range(5):
            rrect(ctx, 28 + i * 106, 610, 86, 92, 22, fill=(0.06, 0.08, 0.16), stroke=(0.22, 0.26, 0.38), lw=4)
            rrect(ctx, 40 + i * 106, 588, 62, 46, 18, fill=(0.08, 0.10, 0.19), stroke=(0.22, 0.26, 0.38), lw=4)
        # 爆米花桶 / 票根
        ctx.save(); ctx.translate(414, 734); ctx.rotate(0.08)
        poly(ctx, [(-32, -34), (32, -34), (22, 46), (-22, 46)], fill=(0.96, 0.94, 0.86), stroke=INK, lw=5)
        for k in range(4):
            stroke_line(ctx, [(-24 + k * 16, -32), (-18 + k * 15, 44)], (0.82, 0.30, 0.28), 7, 0.85)
        ctx.restore()
        rrect(ctx, 72, 716, 100, 44, 8, fill=(1.0, 0.86, 0.60), stroke=INK, lw=4)
        ctx.save(); ctx.set_dash([5, 5]); ctx.move_to(118, 716); ctx.line_to(118, 760); src(ctx, INK); ctx.set_line_width(3); ctx.stroke(); ctx.restore()
    # 顶部与底部之间的暗角
    g2 = cairo.LinearGradient(0, 760, 0, 960)
    g2.add_color_stop_rgba(0.0, 0.04, 0.05, 0.10, 0.0)
    g2.add_color_stop_rgba(1.0, 0.04, 0.05, 0.10, 0.78)
    ctx.set_source(g2); ctx.rectangle(0, 760, W, 200); ctx.fill()
    # 底部金句卡片
    if bubble:
        lines = wrap_cjk(bubble, 14, 2)
        bh = 26 + len(lines) * 28
        cy = 802
        rrect(ctx, 62, cy - bh / 2 + 5, 416, bh, 14, fill=(0.0, 0.0, 0.0), stroke=None, lw=0, alpha=0.28)
        rrect(ctx, 60, cy - bh / 2, 420, bh, 14, fill=(0.09, 0.11, 0.20), stroke=YELLOW, lw=3, alpha=0.94)
        for i, ln in enumerate(lines):
            draw_text(ctx, ln, W / 2, cy - bh / 2 + 32 + i * 28, 21, fill=CREAM, stroke=None, lw=0)
    # 胶片齿孔边框
    for yy in range(250, 900, 42):
        rrect(ctx, 6, yy, 12, 20, 4, fill=(0.95, 0.92, 0.82), stroke=None, lw=0, alpha=0.25)
        rrect(ctx, W - 18, yy, 12, 20, 4, fill=(0.95, 0.92, 0.82), stroke=None, lw=0, alpha=0.25)
    _draw_chrome(ctx, scene, idx, total, t, dur)


def _draw_special_scene(ctx, scene, t, idx, total, dur):
    if FORMAT == "tech_explainer":
        _draw_tech_scene(ctx, scene, t, idx, total, dur)
    elif FORMAT == "ledger":
        _draw_ledger_scene(ctx, scene, t, idx, total, dur)
    elif FORMAT == "cinema":
        _draw_cinema_scene(ctx, scene, t, idx, total, dur)


def draw_scene(ctx, scene, t, idx, total, dur):
    if FORMAT in ("tech_explainer", "ledger", "cinema"):
        _draw_special_scene(ctx, scene, t, idx, total, dur)
        return
    text = scene.get("text") or ""
    sub = scene.get("sub") or ""
    bubble = scene.get("bubble") or ""
    bg = scene.get("scene") or "living"
    prop = scene.get("prop") or "none"
    cast = scene.get("cast") or "cat"
    action = scene.get("action") or "sit"
    speaker = scene.get("speaker") or ""
    fx = scene.get("fx") or ""
    mood = {"shock": "shock", "peek": "confused", "proud": "proud", "knead": "happy",
            "wag": "happy", "sit": "happy"}.get(action, "happy")
    if idx % 2 == 1 and action == "sit":
        mood = "happy"

    # 背景 + 轻微镜头呼吸（整体 1% 推近）
    ctx.save()
    ctx.translate(W / 2, H / 2)
    z = 1.0 + 0.012 * t / max(dur, 0.1)
    ctx.scale(z, z)
    ctx.translate(-W / 2, -H / 2)
    SCENE_DRAW.get(bg, scene_living)(ctx, t, prop)
    if fx == "rain" and bg == "park":
        src(ctx, (0.62, 0.72, 0.82), 0.26); ctx.rectangle(0, 0, W, H); ctx.fill()
        draw_rain_clouds(ctx, t)
    # 场景专属大道具（在角色后面）
    if prop == "toolbox":
        draw_prop_toolbox(ctx, 400, 700, t)
    elif prop == "toy":
        draw_prop_toy(ctx, 390, 730, t)
    if fx == "rain" and bg == "park":
        draw_rain_fx(ctx, t)
    if fx == "rain" and bg == "living":
        draw_window_rain(ctx, t)

    # 角色定位（lead/helper 按作家风格绘制不同角色）
    on_bed = prop == "bed" and bg == "bedroom"
    base_y = 706 if on_bed else 774
    if on_bed and cast == "lead":
        chars = [("lead", 232, 0.88, 0.0)]
    elif cast == "both":
        chars = [("lead", 165, 0.84, 0.0), ("helper", 375, 0.82, 1.3)]
    elif cast == "helper":
        chars = [("helper", 275, 0.98, 1.3)]
    else:
        chars = [("lead", 275, 0.98, 0.0)]

    def _char_def(role):
        return LEAD_CHAR if role == "lead" else HELPER_CHAR

    # 说话角色与头顶位置（气泡尾巴指向角色）
    sp = chars[0]
    if len(chars) > 1 and speaker == "helper" and chars[1][0] == "helper":
        sp = chars[1]
    elif speaker == "helper" and chars[0][0] == "helper":
        sp = chars[0]
    sp_kind = _char_def(sp[0]).get("kind") or ("cat" if sp[0] == "lead" else "dog")
    speaker_x = sp[1]
    speaker_head_y = base_y - (296 if sp_kind in ("cat", "dog") else 292) * sp[2]

    for role, x, sc, seed in chars:
        cd = _char_def(role)
        kind = cd.get("kind") or ("cat" if role == "lead" else "dog")
        default_body = ORANGE if kind == "cat" else (DOG_BODY if kind == "dog" else (0.55, 0.80, 0.95))
        default_accent = ORANGE_D if kind == "cat" else (DOG_EAR if kind == "dog" else (0.22, 0.52, 0.78))
        body = _rgb(cd.get("body"), default_body)
        accent = _rgb(cd.get("accent"), default_accent)
        draw_shadow(ctx, x, base_y + 8, 88 * sc, 20 * sc)
        if kind == "cat":
            draw_cat(ctx, x, base_y, sc, t, mood, action, seed)
        elif kind == "dog":
            draw_dog(ctx, x, base_y, sc, t, mood if action != "knead" else "happy", action if action != "knead" else "wag", seed)
        elif kind == "robot":
            draw_robot(ctx, x, base_y, sc, t, mood, action, seed, body, accent)
        elif kind == "owl":
            draw_owl(ctx, x, base_y, sc, t, mood, action, seed, body, accent)
        elif kind == "fox":
            draw_fox(ctx, x, base_y, sc, t, mood, action, seed, body, accent)
        else:
            draw_cat(ctx, x, base_y, sc, t, mood, action, seed)
        if action == "knead" and kind == "cat":
            # 踩奶小动作提示
            for k in range(3):
                yy = base_y - 10 - ((t * 60 + k * 22) % 55)
                stroke_line(ctx, [(x - 70 - k * 8, yy), (x - 84 - k * 8, yy - 10)], PINK, 4, 0.75 * (1 - ((t * 60 + k * 22) % 55) / 55))
                stroke_line(ctx, [(x + 70 + k * 8, yy), (x + 84 + k * 8, yy - 10)], PINK, 4, 0.75 * (1 - ((t * 60 + k * 22) % 55) / 55))

    # 道具/动作/天气叠加：让每句台词都有对应画面
    if prop == "slipper":
        draw_slipper_prop(ctx, t)
    if prop == "blanket":
        draw_blanket_over(ctx, chars, base_y, t)
    if fx == "rain" and bg == "park":
        draw_rain_front(ctx, t)
    if scene.get("wet"):
        draw_wet_fx(ctx, chars, base_y, t)
    draw_action_fx(ctx, action, chars, base_y, t)
    # 四角的可爱小装饰
    draw_sparkles(ctx, t, action, idx)
    ctx.restore()

    # 顶部系列标签（按系列名自适应宽度）
    label_text = SPEC.get("series") or (LEAD_CHAR.get("name") or "主角") + "的小剧场"
    label_w = min(W - 44, max(170, text_ext(ctx, label_text, 16, True).width + 78))
    rrect(ctx, 24, 28, label_w, 34, 17, fill=INK, stroke=None, lw=0, alpha=0.92)
    star(ctx, 45, 45, 7, fill=CREAM, stroke=None, lw=0, rot=0.2)
    draw_text(ctx, label_text, 64, 51, 16, fill=CREAM, stroke=None, lw=0, align="left")

    # 顶部大字标题（带粗描边，轻弹入；9 字内单行，长标题均分两行避免孤字）
    if len(text) <= 6:
        title_lines, size = [text], 58
    elif len(text) <= 9:
        title_lines, size = [text], 52
    elif len(text) <= 18:
        half = (len(text) + 1) // 2
        title_lines = [text[:half], text[half:]]
        size = 50 if len(text) <= 14 else 46
    else:
        title_lines = wrap_cjk(text, 9, 2)
        size = 44
    pop = 1.0 + 0.08 * max(0.0, 1.0 - t / 0.22)
    y0 = 132 if len(title_lines) == 1 else 114
    end_y = draw_multiline(ctx, title_lines, W / 2, y0, size, fill=YELLOW, stroke=INK, lw=13, line_h=1.08, pop=pop)
    # 小字副标题（药丸底，自适应宽度）
    if sub:
        sub_lines = wrap_cjk(sub, 18, 2)
        sy = min(end_y + 4, 232)
        bh = 13 + len(sub_lines) * 24
        maxw = max(text_ext(ctx, ln, 20, True).width for ln in sub_lines)
        bw = min(W - 44, max(160, maxw + 46))
        rrect(ctx, W / 2 - bw / 2, sy, bw, bh, 15, fill=INK, stroke=None, lw=0, alpha=0.84)
        for i, ln in enumerate(sub_lines):
            draw_text(ctx, ln, W / 2, sy + 24 + i * 24, 20, fill=CREAM, stroke=None, lw=0)

    # 对话气泡（在标题下面、角色头顶上）
    if bubble:
        bx = 190 if speaker_x < W / 2 else 350
        draw_speech_bubble(ctx, bubble, bx, speaker_head_y - 68, t, speaker_x, speaker_head_y)

    # 底部进度小圆点 + 剧集标记
    dots_y = 906
    start_x = W / 2 - (total - 1) * 13
    for i in range(total):
        if i == idx:
            rrect(ctx, start_x + i * 26 - 12, dots_y - 6, 24, 12, 6, fill=CREAM, stroke=INK, lw=5)
        else:
            ell(ctx, start_x + i * 26, dots_y, 5, 5, fill=CREAM, stroke=INK, lw=4, alpha=0.76)

    # 转场：开头淡入、结尾轻微淡出
    fade = 0.0
    if t < 0.16:
        fade = 1.0 - t / 0.16
    elif t > dur - 0.14:
        fade = (t - (dur - 0.14)) / 0.14
    if fade > 0.001:
        src(ctx, (1.0, 0.965, 0.88), min(1.0, fade)); ctx.paint()


def main():
    scenes = SPEC["scenes"]
    total_frames = sum(max(1, int(round(float(s["duration"]) * FPS))) for s in scenes)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(CRF),
           "-profile:v", "baseline", "-pix_fmt", "yuv420p", "-g", "30",
           "-movflags", "+faststart", str(OUT)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    ctx = cairo.Context(surface)
    ctx.set_antialias(cairo.ANTIALIAS_BEST)
    try:
        for idx, sc in enumerate(scenes):
            dur = float(sc["duration"])
            frames = max(1, int(round(dur * FPS)))
            for f in range(frames):
                t = f / FPS
                # 清屏
                ctx.save()
                ctx.identity_matrix()
                ctx.set_source_rgb(1.0, 0.965, 0.88)
                ctx.paint()
                ctx.restore()
                ctx.save()
                draw_scene(ctx, sc, t, idx, len(scenes), dur)
                ctx.restore()
                surface.flush()
                proc.stdin.write(surface.get_data())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        rc = proc.wait(timeout=30)
        if rc != 0:
            raise RuntimeError("ffmpeg failed: " + err[-700:])
    finally:
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass
    if not OUT.is_file() or OUT.stat().st_size < 1000:
        raise RuntimeError("视频渲染结果为空")

if __name__ == "__main__":
    main()
'''


def render_video(spec_raw: dict | None, author_name: str = "AI 作家", crf: int = 30,
                 fallback_title: str = "", fallback_caption: str = "") -> dict:
    """生成临时插画渲染代码 -> 执行 -> 校验 -> 复制到 uploads/media -> 删除临时代码与缓存。"""
    cleanup_stale()
    spec = normalize_spec(spec_raw, author_name, fallback_title, fallback_caption)
    media_dir = MEDIA_DIR
    media_dir.mkdir(parents=True, exist_ok=True)
    out_name = "ai_video_%d_%s.mp4" % (int(time.time()), secrets.token_hex(5))
    final_path = media_dir / out_name
    td = Path(tempfile.mkdtemp(prefix=TMP_PREFIX))
    try:
        script_path = td / "render_cartoon.py"
        src = _CARTOON_JOB.replace("__SPEC__", repr(spec)).replace("__CRF__", str(int(crf)))
        script_path.write_text(src, encoding="utf-8")
        out_tmp = td / "out.mp4"
        proc = subprocess.run(["/usr/bin/python3", str(script_path), str(out_tmp)], cwd=str(td),
                              capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or not out_tmp.is_file() or out_tmp.stat().st_size < 1000:
            err = (proc.stderr or proc.stdout or "").strip()[-500:]
            raise ValueError("插画视频渲染失败：" + (err or "未知错误"))
        size = out_tmp.stat().st_size
        if size > MAX_BYTES and crf < 37:
            shutil.rmtree(td, ignore_errors=True)
            td = Path(tempfile.mkdtemp(prefix=TMP_PREFIX))
            return render_video(spec, author_name, crf=min(37, crf + 6))
        shutil.copyfile(out_tmp, final_path)
        dur = 0.0
        try:
            info = subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(final_path)],
                text=True, timeout=10).strip()
            dur = round(float(info or 0), 2)
        except Exception:
            pass
        return {
            "ok": True, "filename": out_name, "url": f"/uploads/media/{out_name}", "type": "video",
            "mime": "video/mp4", "bytes": final_path.stat().st_size, "duration": dur,
            "width": WIDTH, "height": HEIGHT, "fps": FPS, "crf": int(crf),
            "style": "cairo_cartoon_v2", "spec": spec, "code_removed": True,
        }
    finally:
        shutil.rmtree(td, ignore_errors=True)
        try:
            cleanup_stale(older_than=300)
        except Exception:
            pass


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="测试 AI 插画短视频渲染")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--out", default="")
    ap.add_argument("--frame", default="", help="额外导出某秒画面截图到该路径")
    ap.add_argument("--at", type=float, default=1.2)
    args = ap.parse_args()
    demo = {
        "title": "它以为床是踩软的",
        "caption": "橘团不知道什么叫踩奶，只知道猎人的床太硬了。",
        "mood": "warm",
        "series": "橘团 & 年糕的日常",
        "scenes": [
            {"text": "它以为床是踩软的", "sub": "橘团不知道什么是踩奶", "bubble": "踩踩踩～",
             "scene": "bedroom", "prop": "bed", "cast": "cat", "action": "knead", "duration": 3.0},
            {"text": "越踩越起劲", "sub": "床：谢谢你啊", "bubble": "再踩两下就软了",
             "scene": "bedroom", "prop": "bed", "cast": "cat", "action": "knead", "duration": 3.0},
            {"text": "被当场抓包", "sub": "橘团：我什么都没干", "bubble": "诶？！",
             "scene": "bedroom", "prop": "bed", "cast": "both", "action": "shock", "duration": 3.0},
        ],
    }
    res = render_video(demo, "小满")
    if args.out:
        shutil.copyfile(str(MEDIA_DIR / res["filename"]), args.out)
    if args.frame:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", str(args.at), "-i",
                        str(MEDIA_DIR / res["filename"]), "-frames:v", "1", args.frame], check=False)
    print(json.dumps({k: v for k, v in res.items() if k != "spec"}, ensure_ascii=False))
