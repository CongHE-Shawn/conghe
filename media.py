#!/usr/bin/env python3
"""Media handling for 琮盉: local avatar compression (ffmpeg), covers and attachments."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
UPLOADS = BASE_DIR / "uploads"
AVATARS = UPLOADS / "avatars"
COVERS = UPLOADS / "covers"
ATTACHMENTS = UPLOADS / "attachments"
MEDIA = UPLOADS / "media"
MESSAGES = UPLOADS / "messages"

FFMPEG = "/usr/bin/ffmpeg"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
ATTACHMENT_EXTS = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".zip": "application/zip",
    ".rar": "application/vnd.rar",
    ".7z": "application/x-7z-compressed",
    ".gz": "application/gzip",
    ".tar": "application/x-tar",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".epub": "application/epub+zip",
}
MAX_AVATAR_BYTES = 8 * 1024 * 1024
MAX_COVER_BYTES = 10 * 1024 * 1024
MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024
MAX_ATTACHMENTS_PER_POST = 8
MAX_POST_VIDEO_BYTES = 35 * 1024 * 1024
MAX_POST_GIF_BYTES = 12 * 1024 * 1024
MAX_DM_MEDIA_BYTES = 25 * 1024 * 1024
POST_MEDIA_EXTS = {".mp4": "video/mp4", ".webm": "video/webm", ".gif": "image/gif"}
DM_MEDIA_EXTS = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
    ".mp4": "video/mp4", ".webm": "video/webm",
}


def ensure_dirs() -> None:
    for d in (AVATARS, COVERS, ATTACHMENTS, MEDIA, MESSAGES, UPLOADS / "themes", UPLOADS / "plugins"):
        d.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# 本地上传去重（MD5）：相同字节的视频/图片直接引用已有文件，不再重复落盘。
# 目录级内存索引：首次使用扫描已有文件，之后只对新增文件算 MD5。
# ---------------------------------------------------------------------------
_MD5_LOCK = threading.RLock()
_MD5_FILES: dict[str, dict[str, str]] = {}   # subdir -> {filename: md5}
_MD5_INDEX: dict[str, dict[str, str]] = {}   # subdir -> {md5: filename}


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data or b"").hexdigest()


def _md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sync_md5_index_locked(subdir: str) -> dict[str, str]:
    """必须持有 _MD5_LOCK。同步目录文件与内存 MD5 索引。"""
    d = UPLOADS / subdir
    cur = _MD5_FILES.setdefault(subdir, {})
    names: set[str] = set()
    if d.is_dir():
        for p in d.iterdir():
            if p.is_file():
                names.add(p.name)
    for name in list(cur):
        if name not in names:
            cur.pop(name, None)
    for name in names:
        if name not in cur:
            try:
                cur[name] = _md5_file(d / name)
            except OSError:
                pass
    idx = {digest: name for name, digest in cur.items()}
    _MD5_INDEX[subdir] = idx
    return idx


def _lookup_by_md5_locked(subdir: str, digest: str) -> Path | None:
    idx = _sync_md5_index_locked(subdir)
    name = idx.get(digest)
    if not name:
        return None
    p = (UPLOADS / subdir / name).resolve()
    try:
        p.relative_to((UPLOADS / subdir).resolve())
    except ValueError:
        return None
    return p if p.is_file() else None


def _register_md5_locked(subdir: str, name: str, digest: str) -> None:
    _MD5_FILES.setdefault(subdir, {})[name] = digest
    _MD5_INDEX.setdefault(subdir, {})[digest] = name


def _referenced_by_db(subdir: str, url: str) -> bool:
    """共享文件安全：数据库中仍被引用时不删除本地文件。"""
    try:
        import db
        if subdir == "media":
            n = db.scalar("SELECT COUNT(*) FROM posts WHERE media_url=%s", (url,))
        elif subdir == "covers":
            n = db.scalar("SELECT COUNT(*) FROM posts WHERE cover=%s", (url,))
        elif subdir == "messages":
            n = db.scalar("SELECT COUNT(*) FROM messages WHERE media_url=%s", (url,))
        else:
            n = 0
        return int(n or 0) > 0
    except Exception:
        # 数据库异常时保守处理：不删除，避免误删被共享引用的文件
        return subdir in ("media", "covers", "messages")


def _clean_filename(name: str) -> str:
    name = os.path.basename((name or "file").replace("\\", "/"))
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", name).strip(" .")
    return name[:120] or "file"


def _run_ffmpeg(args: list[str], timeout: int = 40) -> None:
    proc = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise ValueError("图片处理失败：" + proc.stderr.decode("utf-8", "replace")[:180])


def _compress_with_ffmpeg(src: Path, dst: Path, vf: str, q_values=(4, 8, 13)) -> int:
    last = 0
    for q in q_values:
        _run_ffmpeg(["-i", str(src), "-vf", vf, "-frames:v", "1", "-q:v", str(q), str(dst)])
        last = dst.stat().st_size
        if last <= 180 * 1024:
            break
    return last


def save_avatar(data: bytes, filename: str, user_id: int) -> dict:
    ensure_dirs()
    ext = Path(filename or "").suffix.lower()
    if ext not in IMAGE_EXTS:
        raise ValueError("头像仅支持 PNG / JPG / WEBP / GIF / BMP")
    if not data or len(data) > MAX_AVATAR_BYTES:
        raise ValueError("头像文件为空或超过 8MB")
    name = f"u{int(user_id)}_{int(time.time())}_{secrets.token_hex(3)}.jpg"
    dst = AVATARS / name
    with tempfile.TemporaryDirectory(prefix="conghe-avatar-") as td:
        tmp = Path(td) / ("src" + ext)
        tmp.write_bytes(data)
        size = _compress_with_ffmpeg(tmp, dst, "scale=256:256:force_original_aspect_ratio=increase,crop=256:256")
    old = None
    return {"filename": name, "url": f"/uploads/avatars/{name}", "path": str(dst), "bytes": size, "raw_bytes": len(data)}


def save_cover(data: bytes, filename: str) -> dict:
    ensure_dirs()
    ext = Path(filename or "").suffix.lower()
    if ext not in IMAGE_EXTS:
        raise ValueError("封面仅支持 PNG / JPG / WEBP / GIF / BMP")
    if not data or len(data) > MAX_COVER_BYTES:
        raise ValueError("封面上传失败：文件为空或超过 10MB")
    with tempfile.TemporaryDirectory(prefix="conghe-cover-") as td:
        tmp = Path(td) / ("src" + ext)
        tmp.write_bytes(data)
        out = Path(td) / "out.jpg"
        size = _compress_with_ffmpeg(tmp, out, "scale='min(1280,iw)':-2", q_values=(4, 8))
        digest = _md5_file(out)
        with _MD5_LOCK:
            existing = _lookup_by_md5_locked("covers", digest)
            if existing is not None:
                return {"filename": existing.name, "url": f"/uploads/covers/{existing.name}", "path": str(existing),
                        "bytes": existing.stat().st_size, "raw_bytes": len(data), "md5": digest, "reused": True}
            name = f"cover_{int(time.time())}_{secrets.token_hex(4)}.jpg"
            dst = COVERS / name
            shutil.copyfile(out, dst)
            _register_md5_locked("covers", name, digest)
    return {"filename": name, "url": f"/uploads/covers/{name}", "path": str(dst), "bytes": size,
            "raw_bytes": len(data), "md5": digest, "reused": False}


def save_attachment(data: bytes, filename: str) -> dict:
    ensure_dirs()
    clean = _clean_filename(filename)
    ext = Path(clean).suffix.lower()
    if ext not in ATTACHMENT_EXTS:
        raise ValueError(f"不支持上传该类型附件：{ext or '无扩展名'}")
    if not data or len(data) > MAX_ATTACHMENT_BYTES:
        raise ValueError("附件为空或超过 32MB")
    bucket = time.strftime("%Y%m")
    d = ATTACHMENTS / bucket
    d.mkdir(parents=True, exist_ok=True)
    stored = f"{int(time.time())}_{secrets.token_hex(6)}{ext}"
    dst = d / stored
    dst.write_bytes(data)
    return {
        "filename": stored, "original_name": clean, "ext": ext, "bytes": len(data),
        "mime": ATTACHMENT_EXTS.get(ext, "application/octet-stream"),
        "url": f"/uploads/attachments/{bucket}/{stored}", "path": str(dst), "bucket": bucket,
    }


def remove_upload(rel_or_name: str, subdir: str) -> None:
    if not rel_or_name:
        return
    name = os.path.basename(rel_or_name)
    target = (UPLOADS / subdir / name).resolve()
    try:
        target.relative_to((UPLOADS / subdir).resolve())
    except ValueError:
        return
    # 去重共享文件：只要还有帖子/消息引用，就不能删除
    url = f"/uploads/{subdir}/{name}"
    if _referenced_by_db(subdir, url):
        return
    if target.is_file():
        try:
            target.unlink()
        except OSError:
            return
    with _MD5_LOCK:
        files = _MD5_FILES.get(subdir)
        if files and name in files:
            digest = files.pop(name)
            idx = _MD5_INDEX.get(subdir)
            if idx and idx.get(digest) == name:
                idx.pop(digest, None)


def human_size(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"

def save_post_media(data: bytes, filename: str) -> dict:
    """短帖视频/GIF：先按 MD5 比对本地上传目录，有完全相同的文件直接引用，不重复保存。"""
    ensure_dirs()
    clean = _clean_filename(filename)
    ext = Path(clean).suffix.lower()
    if ext not in POST_MEDIA_EXTS:
        raise ValueError("视频/GIF 仅支持 MP4 / WEBM / GIF")
    if not data:
        raise ValueError("媒体文件为空")
    limit = MAX_POST_GIF_BYTES if ext == ".gif" else MAX_POST_VIDEO_BYTES
    if len(data) > limit:
        raise ValueError(f"文件超过 {limit // (1024 * 1024)}MB")
    kind = "gif" if ext == ".gif" else "video"
    digest = md5_bytes(data)
    with _MD5_LOCK:
        existing = _lookup_by_md5_locked("media", digest)
        if existing is not None:
            eext = existing.suffix.lower()
            ekind = "gif" if eext == ".gif" else "video"
            return {"filename": existing.name, "url": f"/uploads/media/{existing.name}", "type": ekind,
                    "mime": POST_MEDIA_EXTS.get(eext, "application/octet-stream"), "bytes": existing.stat().st_size,
                    "path": str(existing), "md5": digest, "reused": True}
        name = f"{kind}_{int(time.time())}_{secrets.token_hex(5)}{ext}"
        dst = MEDIA / name
        dst.write_bytes(data)
        _register_md5_locked("media", name, digest)
    return {"filename": name, "url": f"/uploads/media/{name}", "type": kind, "mime": POST_MEDIA_EXTS[ext],
            "bytes": len(data), "path": str(dst), "md5": digest, "reused": False}


def _dm_existing_result(existing: Path, clean: str, digest: str) -> dict:
    eext = existing.suffix.lower()
    if eext in (".mp4", ".webm"):
        etype, mime = "video", DM_MEDIA_EXTS.get(eext, "video/mp4")
    elif eext == ".gif":
        etype, mime = "gif", "image/gif"
    else:
        etype, mime = "image", "image/jpeg"
    return {"filename": existing.name, "url": f"/uploads/messages/{existing.name}", "type": etype, "name": clean,
            "mime": mime, "bytes": existing.stat().st_size, "md5": digest, "reused": True}


def save_dm_media(data: bytes, filename: str) -> dict:
    """私信媒体：图片自动压成 JPEG（GIF 保留动图），视频原样保存；相同 MD5 直接引用已有文件。"""
    ensure_dirs()
    clean = _clean_filename(filename)
    ext = Path(clean).suffix.lower()
    if ext not in DM_MEDIA_EXTS:
        raise ValueError("私信媒体仅支持 PNG / JPG / WEBP / GIF / MP4 / WEBM")
    if not data:
        raise ValueError("媒体文件为空")
    if len(data) > MAX_DM_MEDIA_BYTES:
        raise ValueError("私信媒体不能超过 25MB")
    if ext in (".mp4", ".webm"):
        digest = md5_bytes(data)
        with _MD5_LOCK:
            existing = _lookup_by_md5_locked("messages", digest)
            if existing is not None:
                return _dm_existing_result(existing, clean, digest)
            name = f"dm_video_{int(time.time())}_{secrets.token_hex(5)}{ext}"
            (MESSAGES / name).write_bytes(data)
            _register_md5_locked("messages", name, digest)
        return {"filename": name, "url": f"/uploads/messages/{name}", "type": "video", "name": clean,
                "mime": DM_MEDIA_EXTS[ext], "bytes": len(data), "md5": digest, "reused": False}
    if ext == ".gif":
        digest = md5_bytes(data)
        with _MD5_LOCK:
            existing = _lookup_by_md5_locked("messages", digest)
            if existing is not None:
                return _dm_existing_result(existing, clean, digest)
            name = f"dm_gif_{int(time.time())}_{secrets.token_hex(5)}.gif"
            (MESSAGES / name).write_bytes(data)
            _register_md5_locked("messages", name, digest)
        return {"filename": name, "url": f"/uploads/messages/{name}", "type": "gif", "name": clean,
                "mime": "image/gif", "bytes": len(data), "md5": digest, "reused": False}
    with tempfile.TemporaryDirectory(prefix="conghe-dm-") as td:
        tmp = Path(td) / ("src" + ext)
        tmp.write_bytes(data)
        out = Path(td) / "out.jpg"
        size = _compress_with_ffmpeg(tmp, out, "scale='min(1600,iw)':-2", q_values=(4, 8, 13))
        digest = _md5_file(out)
        with _MD5_LOCK:
            existing = _lookup_by_md5_locked("messages", digest)
            if existing is not None:
                return _dm_existing_result(existing, clean, digest)
            name = f"dm_img_{int(time.time())}_{secrets.token_hex(5)}.jpg"
            dst = MESSAGES / name
            shutil.copyfile(out, dst)
            _register_md5_locked("messages", name, digest)
    return {"filename": name, "url": f"/uploads/messages/{name}", "type": "image", "name": clean,
            "mime": "image/jpeg", "bytes": size, "md5": digest, "reused": False}
