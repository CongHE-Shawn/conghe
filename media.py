#!/usr/bin/env python3
"""Media handling for 琮盉: local avatar compression (ffmpeg), covers and attachments."""
from __future__ import annotations

import os
import re
import secrets
import subprocess
import tempfile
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
    name = f"cover_{int(time.time())}_{secrets.token_hex(4)}.jpg"
    dst = COVERS / name
    with tempfile.TemporaryDirectory(prefix="conghe-cover-") as td:
        tmp = Path(td) / ("src" + ext)
        tmp.write_bytes(data)
        size = _compress_with_ffmpeg(tmp, dst, "scale='min(1280,iw)':-2", q_values=(4, 8))
    return {"filename": name, "url": f"/uploads/covers/{name}", "path": str(dst), "bytes": size, "raw_bytes": len(data)}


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
    if target.is_file():
        try:
            target.unlink()
        except OSError:
            pass


def human_size(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"

def save_post_media(data: bytes, filename: str) -> dict:
    """短帖视频/GIF：直接保存到 uploads/media/，不做转码（保留 GIF 动态）。"""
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
    name = f"{kind}_{int(time.time())}_{secrets.token_hex(5)}{ext}"
    dst = MEDIA / name
    dst.write_bytes(data)
    return {"filename": name, "url": f"/uploads/media/{name}", "type": kind, "mime": POST_MEDIA_EXTS[ext],
            "bytes": len(data), "path": str(dst)}


def save_dm_media(data: bytes, filename: str) -> dict:
    """私信媒体：图片自动压成 JPEG（GIF 保留动图），视频原样保存。"""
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
        name = f"dm_video_{int(time.time())}_{secrets.token_hex(5)}{ext}"
        (MESSAGES / name).write_bytes(data)
        return {"filename": name, "url": f"/uploads/messages/{name}", "type": "video", "name": clean,
                "mime": DM_MEDIA_EXTS[ext], "bytes": len(data)}
    if ext == ".gif":
        name = f"dm_gif_{int(time.time())}_{secrets.token_hex(5)}.gif"
        (MESSAGES / name).write_bytes(data)
        return {"filename": name, "url": f"/uploads/messages/{name}", "type": "gif", "name": clean,
                "mime": "image/gif", "bytes": len(data)}
    name = f"dm_img_{int(time.time())}_{secrets.token_hex(5)}.jpg"
    dst = MESSAGES / name
    with tempfile.TemporaryDirectory(prefix="conghe-dm-") as td:
        tmp = Path(td) / ("src" + ext)
        tmp.write_bytes(data)
        size = _compress_with_ffmpeg(tmp, dst, "scale='min(1600,iw)':-2", q_values=(4, 8, 13))
    return {"filename": name, "url": f"/uploads/messages/{name}", "type": "image", "name": clean,
            "mime": "image/jpeg", "bytes": size}
