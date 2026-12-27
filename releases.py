#!/usr/bin/env python3
"""客户端发布与自动更新清单：releases/files 存安装包，releases/<platform>.json 存最新版本信息。"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
RELEASES_DIR = BASE_DIR / "releases"
FILES_DIR = RELEASES_DIR / "files"
PLATFORMS = ("android", "desktop")


def ensure_dirs() -> None:
    FILES_DIR.mkdir(parents=True, exist_ok=True)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_path(platform: str) -> Path:
    return RELEASES_DIR / f"{platform}.json"


def load(platform: str) -> dict:
    if platform not in PLATFORMS:
        return {}
    p = manifest_path(platform)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_all() -> dict:
    return {p: load(p) for p in PLATFORMS}


def write_manifest(platform: str, data: dict) -> Path:
    if platform not in PLATFORMS:
        raise ValueError("unknown platform")
    ensure_dirs()
    p = manifest_path(platform)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def file_path(filename: str) -> Path | None:
    ensure_dirs()
    name = (filename or "").strip().lstrip("/")
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    target = (FILES_DIR / name).resolve()
    try:
        target.relative_to(FILES_DIR.resolve())
    except ValueError:
        return None
    return target if target.is_file() else None


def publish(platform: str, src: Path, *, version_code: int, version_name: str,
            notes: str = "", extra: dict | None = None, filename: str | None = None) -> dict:
    """把一个安装包复制进 releases/files 并写入平台最新清单。"""
    if platform not in PLATFORMS:
        raise ValueError("unknown platform")
    src = Path(src)
    if not src.is_file():
        raise FileNotFoundError(src)
    ensure_dirs()
    name = filename or src.name
    if "/" in name or "\\" in name or name.startswith("."):
        raise ValueError("invalid filename")
    dest = FILES_DIR / name
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    with src.open("rb") as rf, tmp.open("wb") as wf:
        for chunk in iter(lambda: rf.read(1024 * 1024), b""):
            wf.write(chunk)
    tmp.replace(dest)
    data = {
        "platform": platform,
        "version_code": int(version_code),
        "version_name": str(version_name),
        "file": name,
        "url": f"/downloads/{name}",
        "sha256": sha256_file(dest),
        "size": dest.stat().st_size,
        "notes": str(notes or "").strip(),
        "published_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if extra:
        for k, v in extra.items():
            if k not in data:
                data[k] = v
    write_manifest(platform, data)
    return data
