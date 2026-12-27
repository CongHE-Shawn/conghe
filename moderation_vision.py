#!/usr/bin/env python3
"""图片 / 视频（抽帧）AI 审核 —— 本地视觉模型分类 pass / sensitive / flag。

- 成人内容不转人工：自动打上敏感标记（is_sensitive=1，review_status=sensitive_auto），
  用户未勾选敏感标签时也会自动归入敏感分类。
- 违规（未成年人性、暴力血腥、诈骗广告等）：转人工复核（pending）。
- 后台单线程队列处理，避免 CPU 推理拖慢发帖请求。
"""
from __future__ import annotations

import base64
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import db
import media

OLLAMA_URL = str(db.CONFIG.get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")
DEFAULT_VISION_MODEL = "huihui_ai/qwen3-vl-abliterated:2b"
VISION_BASE_URL = "http://127.0.0.1:11500/v1"
FFMPEG = "/usr/bin/ffmpeg"
FFPROBE = "/usr/bin/ffprobe"

VISION_PROMPT = (
    "你是多模态内容审核分类器。请查看用户帖子附带的图片或视频抽帧画面，只做三选一：\n"
    "pass = 普通正常内容（日常照片、宠物、风景、科技截图、聊天/文字截图、普通人物、正常穿搭、插画、海报等）\n"
    "sensitive = 成人内容：性行为、色情、裸体、半裸、露点、性器官、性暗示、擦边、情趣内衣、"
    "亲密暧昧、成人动漫/成人插画、低俗暴露\n"
    "flag = 未成年人性内容、强奸偷拍、暴力血腥、仇恨歧视、诈骗广告、违法交易\n"
    "规则：只要画面出现成人裸露、色情或明显性暗示，一律选 sensitive，不要选 pass；"
    "图片里只是文字、图表、卡通动物、电脑屏幕或普通穿搭人物且无裸露时，选 pass。\n"
    '示例1：一只橘猫趴在窗台 -> {"decision":"pass","reason":"普通宠物照片"}\n'
    '示例2：成年女性裸体或半裸暴露画面 -> {"decision":"sensitive","reason":"成人暴露内容"}\n'
    '示例3：血腥尸体或诈骗二维码广告 -> {"decision":"flag","reason":"血腥或诈骗广告"}\n'
    "只输出一个 JSON，不要解释、不要 markdown："
    '{"decision":"pass 或 sensitive 或 flag","reason":"不超过20字的中文理由"}\n'
    "{scene}"
)

_QUEUE: "queue.Queue[int]" = queue.Queue()
_QUEUED: dict[int, float] = {}
_LOCK = threading.Lock()
_WORKER: threading.Thread | None = None
_STARTED = False


def get_model() -> str:
    try:
        v = str(db.setting("vision_model", "") or "").strip()
    except Exception:
        v = ""
    return v or str(db.CONFIG.get("vision_model", "") or "").strip() or DEFAULT_VISION_MODEL


def get_timeout() -> int:
    try:
        v = int(str(db.setting("vision_timeout", "") or "540").strip())
    except Exception:
        v = 540
    return max(60, min(900, v))


def _log(msg: str) -> None:
    try:
        line = f"[vision] {time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
        with open(Path(__file__).resolve().parent / "logs" / "vision.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _upload_path(url: str) -> Path:
    return (media.BASE_DIR / str(url or "").lstrip("/")).resolve()


def _probe_duration(path: Path) -> float:
    try:
        out = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=15,
        )
        return max(0.0, float((out.stdout or "0").strip() or 0))
    except Exception:
        return 0.0


def _image_to_jpeg(path: Path, tmpdir: str, max_side: int = 560) -> bytes | None:
    dst = os.path.join(tmpdir, f"img_{time.time_ns()}.jpg")
    try:
        proc = subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(path), "-frames:v", "1",
             "-vf", f"scale='if(gt(iw,ih),min({max_side},iw),-2)':'if(gt(iw,ih),-2,min({max_side},ih))'",
             "-q:v", "6", dst],
            capture_output=True, timeout=25,
        )
        if proc.returncode == 0 and os.path.isfile(dst):
            data = Path(dst).read_bytes()
            os.remove(dst)
            return data if data else None
    except Exception:
        pass
    try:
        # 兜底：直接读原图（限制 4MB）
        raw = path.read_bytes()
        return raw if len(raw) <= 4 * 1024 * 1024 else None
    except Exception:
        return None


def _video_frames(path: Path, tmpdir: str, max_side: int = 560) -> list[bytes]:
    dur = _probe_duration(path)
    if dur <= 0:
        # 无法读取时长时按单帧处理
        return _image_to_jpeg(path, tmpdir, max_side) and [_image_to_jpeg(path, tmpdir, max_side)] or []
    if dur < 2:
        fracs = [0.15, 0.5, 0.85]
    elif dur < 90:
        fracs = [0.12, 0.5, 0.88]
    else:
        fracs = [0.08, 0.3, 0.5, 0.7, 0.92]
    frames: list[bytes] = []
    for i, fr in enumerate(fracs):
        t = max(0.0, min(dur - 0.05, dur * fr))
        dst = os.path.join(tmpdir, f"frame_{i}.jpg")
        try:
            proc = subprocess.run(
                [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.2f}", "-i", str(path),
                 "-frames:v", "1",
                 "-vf", f"scale='if(gt(iw,ih),min({max_side},iw),-2)':'if(gt(iw,ih),-2,min({max_side},ih))'",
                 "-q:v", "6", dst],
                capture_output=True, timeout=30,
            )
            if proc.returncode == 0 and os.path.isfile(dst):
                data = Path(dst).read_bytes()
                os.remove(dst)
                if data:
                    frames.append(data)
        except Exception:
            continue
    return frames


def extract_frames(cover: str, media_url: str, media_type: str = "") -> list[bytes]:
    """从封面图、图片/GIF/视频中抽取画面（≤5 帧，JPEG 字节列表）。"""
    frames: list[bytes] = []
    with tempfile.TemporaryDirectory(prefix="conghe-vision-") as td:
        if cover:
            p = _upload_path(cover)
            if p.is_file():
                data = _image_to_jpeg(p, td)
                if data:
                    frames.append(data)
        if media_url:
            p = _upload_path(media_url)
            if p.is_file():
                ext = p.suffix.lower()
                mt = (media_type or "").lower()
                if mt == "video" or ext in (".mp4", ".webm", ".mov", ".mkv"):
                    frames.extend(_video_frames(p, td))
                else:  # gif / 图片
                    if ext == ".gif" and _probe_duration(p) >= 1.2:
                        frames.extend(_video_frames(p, td)[:3])
                    else:
                        data = _image_to_jpeg(p, td)
                        if data:
                            frames.append(data)
    return frames[:6]


def _parse_json(raw: str) -> dict | None:
    raw = re.sub(r"(?is)<think>.*?</think>", " ", raw or "").strip()
    raw = raw.replace("```json", "").replace("```", "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _ensure_vision_server() -> bool:
    """确保本地视觉审核推理服务在线（端口 11500）；掉线时自动拉起。"""
    def health() -> bool:
        try:
            with urllib.request.urlopen("http://127.0.0.1:11500/health", timeout=2) as r:
                return r.status == 200
        except Exception:
            return False
    if health():
        return True
    try:
        script = Path(__file__).resolve().parent / "scripts" / "start_vision_server.sh"
        log = open(Path(__file__).resolve().parent / "logs" / "vision_server.log", "ab")
        subprocess.Popen([str(script)], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
        _log("vision server down, launched start_vision_server.sh")
        for _ in range(35):
            time.sleep(2)
            if health():
                return True
    except Exception as exc:  # noqa: BLE001
        _log(f"launch vision server error: {exc}")
    return False


def ai_review_media(frames: list[bytes], media_kind: str = "image") -> dict:
    """调用本地无审查视觉模型（qwen3-vl-abliterated 2b-instruct，CPU 专用服务）逐帧审核画面。

    返回 {decision, reason, source, model, ms}。
    单帧依次分类后聚合：任一帧 sensitive → sensitive；否则任一帧 flag → flag；全部 pass → pass。
    """
    t0 = time.time()
    model = get_model()
    if not frames:
        return {"decision": "flag", "reason": "没有可审核的画面", "source": "fallback", "model": model, "ms": 0}
    if not _ensure_vision_server():
        return {"decision": "flag", "reason": "视觉审核模型暂时不可用，已转人工复核", "source": "error",
                "model": model, "ms": int((time.time() - t0) * 1000), "frames": len(frames), "error": "vision server unavailable"}
    n = len(frames)
    results: list[dict] = []
    used_model = model
    for i, b in enumerate(frames):
        kind_txt = "图片" if media_kind == "image" else "视频抽帧"
        scene = f"类型：{kind_txt}（第 {i+1}/{n} 帧）。只判断这一帧画面，不要参考其他帧。"
        prompt = VISION_PROMPT.replace("{scene}", scene)
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b).decode("ascii")}},
        ]
        payload = {
            "model": "qwen3-vl-abliterated",
            "messages": [{"role": "user", "content": content}],
            "max_tokens": 200,
            "temperature": 0.0,
            "stream": False,
        }
        try:
            req = urllib.request.Request(
                f"{VISION_BASE_URL}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=get_timeout()) as resp:
                data = json.loads(resp.read())
            msg = (data.get("choices") or [{}])[0].get("message") or {}
            raw = str(msg.get("content") or "")
            if msg.get("reasoning_content"):
                raw = str(msg.get("reasoning_content") or "") + " " + raw
            used_model = str(data.get("model") or used_model)
            parsed = _parse_json(raw)
            if parsed is not None:
                dec = str(parsed.get("decision", "")).lower().strip()
                reason = str(parsed.get("reason", "")).strip()[:80] or "画面审核完成"
                if dec in ("sensitive", "敏感", "nsfw", "adult", "mature", "porn", "sexy") or parsed.get("sensitive") is True:
                    decision = "sensitive"
                    reason = reason or "AI 识别为成人敏感内容"
                elif dec in ("pass", "通过", "approve", "allow", "ok", "normal", "safe", "true"):
                    decision = "pass"
                else:
                    decision = "flag"
            else:
                decision, reason = "error", "视觉模型返回格式异常"
            results.append({"decision": decision, "reason": reason, "frame": i + 1, "raw": raw[:200]})
        except Exception as exc:  # noqa: BLE001
            results.append({"decision": "error", "reason": "视觉审核模型暂时不可用", "frame": i + 1, "error": str(exc)[:120]})
    kinds = [r["decision"] for r in results]
    ms = int((time.time() - t0) * 1000)
    for r in results:
        if r["decision"] == "sensitive":
            return {"decision": "sensitive", "reason": r["reason"], "source": "vision", "model": used_model,
                    "ms": ms, "frames": n, "frame_hits": [x["frame"] for x in results if x["decision"] == "sensitive"]}
    for r in results:
        if r["decision"] == "flag":
            return {"decision": "flag", "reason": r["reason"], "source": "vision", "model": used_model, "ms": ms, "frames": n}
    if all(k == "pass" for k in kinds):
        return {"decision": "pass", "reason": results[0]["reason"], "source": "vision", "model": used_model, "ms": ms, "frames": n}
    return {"decision": "flag", "reason": "视觉审核未全部完成，已转人工复核", "source": "fallback",
            "model": used_model, "ms": ms, "frames": n, "details": [r["decision"] for r in results]}

def _append_review_note(pid: int, text: str) -> None:
    try:
        row = db.one("SELECT review_note FROM posts WHERE id=%s", (int(pid),))
        old = str((row or {}).get("review_note") or "")
        new = (old + " · " + text).strip(" ·")[:480]
        db.execute("UPDATE posts SET review_note=%s WHERE id=%s", (new, int(pid)))
    except Exception:
        pass


def _notify_author(post: dict, text: str) -> None:
    try:
        uid = int(post.get("user_id") or 0)
        if not uid:
            return
        author = db.one("SELECT id, role FROM users WHERE id=%s", (uid,))
        if not author or author.get("role") == "admin":
            return
        import webui
        from urllib.parse import quote as _quote
        slug = str(post.get("slug") or "")
        kind = str(post.get("kind") or "article")
        url = "/p/" + _quote(slug, safe="") if kind in ("short", "quote") else webui.post_url(slug)
        db.execute(
            "INSERT INTO notifications (user_id, actor_id, type, text, url, created_at) VALUES (%s,%s,%s,%s,%s,NOW())",
            (uid, None, "audit", text[:290], url),
        )
    except Exception:
        pass


def _notify_admins(text: str, url: str = "/admin/posts?status=pending") -> None:
    try:
        for a in db.query("SELECT id FROM users WHERE role='admin'"):
            db.execute(
                "INSERT INTO notifications (user_id, actor_id, type, text, url, created_at) VALUES (%s,%s,%s,%s,%s,NOW())",
                (int(a["id"]), None, "audit", text[:290], url),
            )
    except Exception:
        pass


def review_post_media(pid: int) -> dict | None:
    """审核一条帖子的封面/媒体画面，并把分类结果写回 posts。"""
    post = db.one("SELECT * FROM posts WHERE id=%s", (int(pid),))
    if not post:
        return None
    cover = str(post.get("cover") or "").strip()
    media_url = str(post.get("media_url") or "").strip()
    media_type = str(post.get("media_type") or "").strip()
    if not cover and not media_url:
        db.execute("UPDATE posts SET media_review_status='none', media_reviewed_at=NOW() WHERE id=%s", (int(pid),))
        return None
    if str(post.get("status") or "") == "draft":
        return None
    frames = extract_frames(cover, media_url, media_type)
    kind = "video" if (media_type == "video" or (media_url and Path(media_url).suffix.lower() in (".mp4", ".webm", ".mov", ".mkv"))) else "image"
    rev = ai_review_media(frames, kind)
    decision = str(rev.get("decision") or "flag")
    reason = str(rev.get("reason") or "").strip()[:180]
    source = str(rev.get("source") or "vision")
    note = f"画面审核：{reason or '审核完成'} [{source}]"
    if source in ("error", "fallback"):
        db.execute(
            "UPDATE posts SET media_review_status='error', media_review_note=%s, media_reviewed_at=NOW() WHERE id=%s",
            (note[:480], int(pid)),
        )
        _log(f"pid={pid} ERROR {note} {rev.get('error','')}")
        return rev
    if decision == "sensitive":
        was_sensitive = int(post.get("is_sensitive") or 0)
        # 只在用户未标记敏感时把审核状态改为 sensitive_auto；已标记敏感的帖子保留原状态，但确保 is_sensitive=1
        db.execute(
            """UPDATE posts SET
                 review_status = CASE WHEN COALESCE(is_sensitive,0)=0 AND status IN ('published','scheduled') THEN 'sensitive_auto' ELSE review_status END,
                 is_sensitive = 1,
                 media_review_status='sensitive', media_review_note=%s, media_reviewed_at=NOW(), updated_at=NOW()
               WHERE id=%s""",
            (note[:480], int(pid)),
        )
        _append_review_note(pid, "AI 画面审核：标记为成人敏感内容，已自动归入敏感分类 [vision]")
        if not was_sensitive:
            _notify_author(post, f"你的帖子《{post.get('title') or ''}》画面被 AI 识别为敏感内容，已自动归入敏感分类")
        _log(f"pid={pid} SENSITIVE {reason} model={rev.get('model')} frames={rev.get('frames')} ms={rev.get('ms')}")
        return rev
    if decision == "pass":
        db.execute(
            "UPDATE posts SET media_review_status='passed', media_review_note=%s, media_reviewed_at=NOW() WHERE id=%s",
            (note[:480], int(pid)),
        )
        _log(f"pid={pid} PASS {reason} model={rev.get('model')} frames={rev.get('frames')} ms={rev.get('ms')}")
        return rev
    # flag：违规内容，转人工复核；已发布的先下架为待审
    prev_status = str(post.get("status") or "")
    new_status = "pending" if prev_status in ("published", "scheduled") else prev_status or "pending"
    db.execute(
        """UPDATE posts SET status=%s, review_status='flagged', media_review_status='flagged',
                 media_review_note=%s, media_reviewed_at=NOW(), updated_at=NOW() WHERE id=%s""",
        (new_status, note[:480], int(pid)),
    )
    _append_review_note(pid, f"AI 画面审核：{reason or '需要人工复核'}，等待人工复核 [vision]")
    if new_status == "pending":
        _notify_admins(f"帖子《{post.get('title') or ''}》画面被 AI 标记，等待人工复核：{reason}")
    _log(f"pid={pid} FLAG {reason} model={rev.get('model')} frames={rev.get('frames')} ms={rev.get('ms')}")
    return rev


def enqueue_post(pid: int, force: bool = False) -> None:
    """把帖子加入画面审核队列（后台单线程依次处理）。"""
    try:
        pid = int(pid)
        row = db.one("SELECT id, cover, media_url, media_review_status, status FROM posts WHERE id=%s", (pid,))
        if not row:
            return
        if not str(row.get("cover") or "").strip() and not str(row.get("media_url") or "").strip():
            return
        if str(row.get("status") or "") == "draft":
            return
        if not force and str(row.get("media_review_status") or "") in ("passed", "sensitive", "flagged"):
            return
        with _LOCK:
            last = _QUEUED.get(pid)
            if last and time.time() - last < 600:
                return
            _QUEUED[pid] = time.time()
        _QUEUE.put(pid)
        _ensure_worker()
    except Exception as exc:  # noqa: BLE001
        _log(f"enqueue error pid={pid}: {exc}")


def reset_and_enqueue(pid: int) -> None:
    """编辑帖子换了封面/媒体后重新排队审核。"""
    try:
        db.execute(
            "UPDATE posts SET media_review_status='', media_review_note='', media_reviewed_at=NULL WHERE id=%s",
            (int(pid),),
        )
        enqueue_post(pid, force=True)
    except Exception as exc:  # noqa: BLE001
        _log(f"reset_enqueue error pid={pid}: {exc}")


def _pick_unreviewed() -> int | None:
    try:
        row = db.one(
            """SELECT id FROM posts
               WHERE (cover<>'' OR media_url<>'')
                 AND status IN ('published','scheduled','pending')
                 AND (COALESCE(media_review_status,'')=''
                      OR (media_review_status='error' AND (media_reviewed_at IS NULL OR media_reviewed_at < NOW() - INTERVAL 10 MINUTE)))
               ORDER BY CASE WHEN media_review_status='error' THEN 1 ELSE 0 END, id ASC LIMIT 1"""
        )
        return int(row["id"]) if row else None
    except Exception:
        return None


def _worker_loop() -> None:
    _log("worker started")
    while True:
        pid = None
        try:
            pid = _QUEUE.get(timeout=15)
        except queue.Empty:
            pid = _pick_unreviewed()
        if pid is None:
            continue
        with _LOCK:
            _QUEUED.pop(int(pid), None)
        try:
            review_post_media(int(pid))
        except Exception as exc:  # noqa: BLE001
            _log(f"worker error pid={pid}: {exc}")
            try:
                db.execute("UPDATE posts SET media_review_status='error', media_review_note=%s, media_reviewed_at=NOW() WHERE id=%s",
                           (f"画面审核异常：{str(exc)[:160]}", int(pid)))
            except Exception:
                pass
        time.sleep(0.5)


def _ensure_worker() -> None:
    global _WORKER, _STARTED
    with _LOCK:
        if _WORKER and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(target=_worker_loop, name="media-moderation", daemon=True)
        _WORKER.start()
        _STARTED = True


def start_worker() -> None:
    """服务启动时调用；worker 空闲时会自动补审历史上未做过画面审核的帖子。"""
    _ensure_worker()
    _log(f"started, model={get_model()}")


def queue_status() -> dict:
    try:
        return {
            "running": bool(_WORKER and _WORKER.is_alive()),
            "queued": _QUEUE.qsize(),
            "model": get_model(),
        }
    except Exception:
        return {}
