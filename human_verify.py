#!/usr/bin/env python3
"""琮盉 · 真人验证（无感设备指纹 + 行为风险检测）.

不答题、不弹拼图：浏览器端/安卓端自动采集设备指纹与环境信息，服务端做风险评分，
正常设备 1 秒左右静默通过；明显是自动化/无头浏览器时直接拦截。

- 每次验证发放一次性 nonce（5 分钟过期），同 IP 失败限流、带蜜罐字段
- 通过后签发 HMAC 签名 token（网页写 HttpOnly Cookie conghe_human，App 存本地并用 X-Human-Token 发送）
- 设备指纹摘要记录在本地 .state/human_devices.json（只存哈希与基础信息，不存原文）
- 默认 7 天有效，站长可在「站点设置」关闭（human_verify_enabled=0）
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from collections import defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / ".state"
SECRET_FILE = STATE_DIR / "human_secret"
DEVICES_FILE = STATE_DIR / "human_devices.json"
COOKIE_NAME = "conghe_human"
TTL_SECONDS = 7 * 86400
CHALLENGE_TTL = 300
MIN_DWELL_SECONDS = 0.40
PASS_SCORE = 60
MAX_FAILS = 12
_LOCK = threading.Lock()
_CHALLENGES: dict[str, dict] = {}
_FAILS: dict[str, deque] = defaultdict(deque)
_ISSUED: dict[str, deque] = defaultdict(deque)
_SECRET: bytes | None = None

_BOT_UA_TOKENS = (
    "headlesschrome", "phantomjs", "selenium", "webdriver", "puppeteer",
    "playwright", "python-requests", "python-urllib", "httpx", "curl/", "wget/",
    "scrapy", "aiohttp", "go-http-client", "libwww-perl", "mechanize",
)
_UUID_RE = re.compile(r"^[0-9a-fA-F-]{16,64}$")


def _secret() -> bytes:
    global _SECRET
    if _SECRET:
        return _SECRET
    try:
        if SECRET_FILE.exists():
            raw = SECRET_FILE.read_text(encoding="utf-8").strip()
            if len(raw) >= 32:
                _SECRET = raw.encode("utf-8")
                return _SECRET
    except Exception:
        pass
    raw = secrets.token_hex(32)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        SECRET_FILE.write_text(raw, encoding="utf-8")
        try:
            os.chmod(SECRET_FILE, 0o600)
        except OSError:
            pass
    except Exception:
        pass
    _SECRET = raw.encode("utf-8")
    return _SECRET


def enabled() -> bool:
    import db
    return db.setting("human_verify_enabled", "1") != "0"


def client_ip(handler) -> str:
    xff = handler.headers.get("X-Forwarded-For") or ""
    if xff:
        return xff.split(",")[0].strip()[:64]
    return (handler.client_address[0] if handler.client_address else "unknown")[:64]


def _cleanup(now: float) -> None:
    dead = [k for k, v in _CHALLENGES.items() if now - v["at"] > CHALLENGE_TTL]
    for k in dead:
        _CHALLENGES.pop(k, None)
    for store in (_FAILS, _ISSUED):
        for ip, dq in list(store.items()):
            while dq and now - dq[0] > 600:
                dq.popleft()
            if not dq:
                store.pop(ip, None)


def _as_dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _as_list(v) -> list:
    return v if isinstance(v, list) else []


def _num(v, default: float = 0.0) -> float:
    try:
        if isinstance(v, bool):
            return float(int(v))
        return float(v)
    except Exception:
        return default


def _int(v, default: int = 0) -> int:
    try:
        return int(float(v))
    except Exception:
        return default


def _truthy(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def _clean_str(v, limit: int = 300) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v)).strip()[:limit]


def issue_challenge(ip: str) -> dict | None:
    """发放一次性验证 nonce（设备检测用，不含题目）。"""
    now = time.time()
    with _LOCK:
        _cleanup(now)
        dq = _ISSUED[ip]
        if len(dq) >= 120:
            return None
        dq.append(now)
        cid = secrets.token_urlsafe(16)
        _CHALLENGES[cid] = {"at": now, "ip": ip}
        return {"id": cid, "nonce": cid, "mode": "fingerprint", "expires_in": CHALLENGE_TTL}


def _record_device(fp_hash: str, kind: str, ip: str, score: int, label: str) -> None:
    """记录设备指纹摘要（哈希），便于站长排查；不保存原始指纹。"""
    if not fp_hash or len(fp_hash) < 16:
        return
    try:
        now = int(time.time())
        data: dict = {}
        if DEVICES_FILE.exists():
            try:
                data = json.loads(DEVICES_FILE.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = {}
            except Exception:
                data = {}
        item = data.get(fp_hash) if isinstance(data.get(fp_hash), dict) else {}
        data[fp_hash] = {
            "first": item.get("first", now), "last": now, "count": int(item.get("count") or 0) + 1,
            "kind": kind, "ip": ip[:64], "score": int(score), "label": label[:80],
        }
        if len(data) > 400:
            keep = sorted(data.items(), key=lambda kv: kv[1].get("last", 0), reverse=True)[:400]
            data = dict(keep)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = DEVICES_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, DEVICES_FILE)
    except Exception:
        pass


def _check_native(payload: dict) -> tuple[bool, str, int]:
    """安卓原生 App：检查设备指纹字段；返回 (ok, error_code, score)。"""
    device_id = _clean_str(payload.get("device_id"), 80)
    fp = _as_dict(payload.get("fp"))
    if not _UUID_RE.match(device_id):
        return False, "bot_detected", 0
    model = _clean_str(fp.get("model") or fp.get("device") or payload.get("model"), 80)
    manufacturer = _clean_str(fp.get("manufacturer") or fp.get("brand"), 80)
    android_id = _clean_str(fp.get("android_id"), 80)
    build_fp = _clean_str(fp.get("fingerprint") or fp.get("build_fingerprint"), 160)
    screen = _as_list(fp.get("screen"))
    locale = _clean_str(fp.get("locale") or fp.get("language"), 40)
    tz = _clean_str(fp.get("tz") or fp.get("timezone"), 60)
    fields = sum(1 for x in (device_id, model, manufacturer, android_id, build_fp, locale, tz) if x)
    if fields < 4 or not model:
        return False, "bot_detected", 0
    score = 60
    if manufacturer and model:
        score += 8
    if android_id:
        score += 8
    if build_fp:
        score += 6
    if len(screen) >= 2 and _int(screen[0]) >= 240 and _int(screen[1]) >= 240:
        score += 8
    if locale:
        score += 4
    if tz:
        score += 4
    if _clean_str(fp.get("hardware"), 60):
        score += 3
    cores = _int(fp.get("cores"), 0)
    if 1 <= cores <= 64:
        score += 3
    if _truthy(fp.get("emulator")):
        score -= 45
    if _truthy(payload.get("webdriver")):
        return False, "bot_detected", 0
    if score < PASS_SCORE:
        return False, "verify_failed", max(score, 0)
    return True, "", min(score, 100)


def _check_web(payload: dict) -> tuple[bool, str, int]:
    """网页浏览器：设备指纹 + 行为信号综合评分；返回 (ok, error_code, score)。"""
    fp = _as_dict(payload.get("fp"))
    behavior = _as_dict(payload.get("behavior"))
    ua = _clean_str(fp.get("ua") or payload.get("ua"), 400)
    if not ua or len(ua) < 20:
        return False, "bot_detected", 0
    low = ua.lower()
    if any(tok in low for tok in _BOT_UA_TOKENS):
        return False, "bot_detected", 0
    if _truthy(fp.get("webdriver")):
        return False, "bot_detected", 0

    canvas = _clean_str(fp.get("canvas"), 64)
    webgl = _clean_str(fp.get("webgl"), 160)
    platform = _clean_str(fp.get("platform"), 60)
    languages = _as_list(fp.get("languages"))
    languages = [l for l in (_clean_str(x, 30) for x in languages) if l]
    timezone = _clean_str(fp.get("timezone"), 60)
    screen = _as_list(fp.get("screen"))
    outer = _as_list(fp.get("outer"))
    inner = _as_list(fp.get("inner"))
    hardware = _int(fp.get("hardwareConcurrency"), 0)
    memory = _num(fp.get("deviceMemory"), 0)
    plugins = _int(fp.get("plugins"), -1)
    fonts = _clean_str(fp.get("fonts"), 64)
    touch = _int(fp.get("touchPoints"), -1)
    dpr = _num(fp.get("dpr"), 0)
    color_depth = _int(fp.get("colorDepth"), 0)

    # 必须有任意可用的指纹信号，否则说明 JS 未真正执行或环境被清空
    if not canvas and not webgl and not platform and not screen:
        return False, "bot_detected", 0

    dwell = _num(behavior.get("dwell_ms"), 0)
    if dwell < 450:
        return False, "too_fast", 0

    trusted = _int(behavior.get("trusted"), 0)
    untrusted = _int(behavior.get("untrusted"), 0)
    events = _int(behavior.get("events"), trusted + untrusted)
    pointer = _int(behavior.get("pointer"), 0) + _int(behavior.get("mouse"), 0)
    touch_ev = _int(behavior.get("touch"), 0)
    keys = _int(behavior.get("key"), 0)
    scroll = _int(behavior.get("scroll"), 0)
    moved = _num(behavior.get("moved"), 0)
    clicks = _int(behavior.get("clicks"), 0)

    if events > 0 and trusted == 0 and untrusted > 0:
        return False, "bot_detected", 0
    if events >= 6 and trusted / max(1, trusted + untrusted) < 0.4:
        return False, "bot_detected", 0

    score = 50
    if canvas and len(canvas) >= 6:
        score += 10
    if webgl and len(webgl) >= 4:
        score += 8
    if platform:
        score += 5
    if languages:
        score += 5
    if timezone:
        score += 4
    if len(screen) >= 2 and _int(screen[0]) >= 200 and _int(screen[1]) >= 200:
        score += 5
    if inner and outer and _int(inner[0]) > 0 and _int(outer[0]) > 0:
        score += 3
    if 1 <= hardware <= 128:
        score += 3
    if 0.5 <= memory <= 64:
        score += 2
    if plugins >= 1:
        score += 4
    elif plugins == 0:
        score -= 10
    if fonts:
        score += 3
    if 0.5 <= dpr <= 5:
        score += 2
    if color_depth >= 16:
        score += 2
    if touch >= 0:
        is_mobile_ua = any(k in low for k in ("mobile", "android", "iphone", "ipad"))
        if (is_mobile_ua and touch >= 1) or (not is_mobile_ua and touch == 0):
            score += 4
    if len(outer) >= 2 and (_int(outer[0]) == 0 or _int(outer[1]) == 0):
        score -= 15

    if dwell >= 900:
        score += 8
    if events >= 1:
        score += 2
    if pointer >= 3 or touch_ev >= 1:
        score += 10
    if keys >= 1 or scroll >= 1 or clicks >= 1:
        score += 3
    if moved >= 8:
        score += 4
    if events >= 3 and trusted == events:
        score += 5

    if score < PASS_SCORE:
        return False, "verify_failed", max(score, 0)
    return True, "", min(score, 100)


def check_verification(cid: str, payload: dict, ip: str) -> tuple[bool, str, str]:
    """校验设备指纹 + 行为。

    返回 (ok, token_or_error_code, message_or_expiry)。
    """
    now = time.time()
    payload = payload if isinstance(payload, dict) else {}
    if (payload.get("website") or "").strip():
        return False, "bot_detected", "检测到异常，请刷新页面后重试"
    with _LOCK:
        _cleanup(now)
        fails = _FAILS[ip]
        if len(fails) >= MAX_FAILS:
            return False, "rate_limited", "尝试次数过多，请 10 分钟后再试"
        ch = _CHALLENGES.pop(cid, None)
        if not ch or ch["ip"] != ip:
            fails.append(now)
            return False, "challenge_expired", "验证已过期，请刷新页面重试"
        if now - ch["at"] > CHALLENGE_TTL:
            fails.append(now)
            return False, "challenge_expired", "验证已过期，请刷新页面重试"
        if now - ch["at"] < MIN_DWELL_SECONDS:
            fails.append(now)
            return False, "too_fast", "检测速度异常，请稍等片刻再试"

    native = _truthy(payload.get("native"))
    if native:
        ok, err_code, score = _check_native(payload)
        kind = "native"
    else:
        ok, err_code, score = _check_web(payload)
        kind = "web"
    if not ok:
        with _LOCK:
            _FAILS[ip].append(now)
        msgs = {
            "bot_detected": "检测到自动化或异常环境，请用正常浏览器/App 重试",
            "verify_failed": "设备环境校验未通过，请点击重新检测",
            "too_fast": "检测速度异常，请稍等片刻再试",
        }
        return False, err_code, msgs.get(err_code, "设备校验未通过，请重试")

    fp = _as_dict(payload.get("fp"))
    canonical = json.dumps({"kind": kind, "device_id": payload.get("device_id") or "", "fp": fp}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    fp_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    label = _clean_str(fp.get("ua") or (str(fp.get("manufacturer") or "") + " " + str(fp.get("model") or "")) or payload.get("ua"), 80)
    _record_device(fp_hash, kind, ip, score, label)
    with _LOCK:
        _FAILS[ip].clear()
    exp = int(now) + TTL_SECONDS
    token = make_token(exp, fp_hash)
    return True, token, str(exp)


def make_token(exp: int | None = None, fp_hash: str = "") -> str:
    exp = int(exp or (time.time() + TTL_SECONDS))
    nonce = secrets.token_urlsafe(12)
    fph = (fp_hash or "0")[:12]
    body = f"v2.{exp}.{nonce}.{fph}"
    sig = hmac.new(_secret(), body.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{body}.{sig}"


def verify_token(token: str | None) -> dict | None:
    token = (token or "").strip()
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 5 or parts[0] != "v2":
        return None
    body = ".".join(parts[:4])
    expect = hmac.new(_secret(), body.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(parts[4], expect):
        return None
    try:
        exp = int(parts[1])
    except ValueError:
        return None
    if exp < time.time():
        return None
    return {"exp": exp, "nonce": parts[2], "fp": parts[3]}


def token_from_handler(handler) -> str:
    tok = handler.headers.get("X-Human-Token") or ""
    if tok:
        return tok
    raw = handler.headers.get("Cookie") or ""
    if raw:
        try:
            from http.cookies import SimpleCookie
            jar = SimpleCookie()
            jar.load(raw)
            if COOKIE_NAME in jar:
                return jar[COOKIE_NAME].value
        except Exception:
            pass
    return ""


def is_verified(handler) -> bool:
    return bool(verify_token(token_from_handler(handler)))


def verify_info(handler) -> dict:
    info = verify_token(token_from_handler(handler))
    return {
        "human_verify": enabled(), "human_ok": bool(info) or not enabled(),
        "expires_at": info["exp"] if info else 0, "mode": "fingerprint",
    }


def cookie_header(token: str) -> str:
    return f"{COOKIE_NAME}={token}; Path=/; Max-Age={TTL_SECONDS}; HttpOnly; SameSite=Lax"


def _is_exempt(path: str, method: str) -> bool:
    if method == "POST":
        if path in ("/verify", "/api/v1/verify/check", "/pulse/api/refresh", "/api/v1/client-error"):
            return True
        return path.startswith("/pulse/api/")
    if path in ("/verify", "/api/v1/server-info", "/favicon.ico", "/robots.txt", "/download"):
        return True
    for pre in ("/static/", "/uploads/", "/theme-assets/", "/pulse/static/", "/pulse/api/", "/api/v1/verify/",
                "/downloads/", "/api/v1/updates/"):
        if path.startswith(pre):
            return True
    return False


def gate(handler, method: str) -> bool:
    """真人验证网关：放行返回 True；拦截并已发送响应返回 False。"""
    path = getattr(handler, "path_dec", "") or "/"
    if _is_exempt(path, method):
        return True
    if not enabled():
        return True
    if is_verified(handler):
        return True
    if getattr(handler, "_wants_json", lambda: False)():
        handler._json({
            "ok": False, "error": "verify_required",
            "message": "请先完成真人验证（设备安全检测），验证后 7 天内无需重复验证",
            "verify_url": "/verify",
        }, 403)
        return False
    raw = getattr(handler, "path", "/") or "/"
    next_url = raw if raw.startswith("/") else "/"
    handler._redirect("/verify?next=" + urllib.parse.quote(next_url, safe=""))
    return False