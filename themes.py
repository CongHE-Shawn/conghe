#!/usr/bin/env python3
"""Theme management for 琮盉: built-in themes + safe ZIP upload/activation."""
from __future__ import annotations

import json
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

import db

BASE_DIR = Path(__file__).resolve().parent
THEMES_DIR = BASE_DIR / "themes"
ALLOWED_EXT = {
    ".json", ".css", ".js", ".html", ".htm", ".svg", ".png", ".jpg", ".jpeg",
    ".webp", ".gif", ".woff", ".woff2", ".ttf", ".otf", ".txt", ".md",
}
MAX_ZIP_BYTES = 8 * 1024 * 1024
MAX_FILES = 120


def safe_slug(value: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", (value or "").strip().lower()).strip("-")
    return s[:50] or "theme"


def _manifest_from_zip(zf: zipfile.ZipFile) -> tuple[dict, str]:
    names = zf.namelist()
    candidates = [n for n in names if n.lower().endswith("theme.json") and n.count("/") <= 1]
    if not candidates:
        raise ValueError("主题包缺少 theme.json（需放在 ZIP 根目录或唯一子目录内）")
    candidates.sort(key=len)
    raw = zf.read(candidates[0]).decode("utf-8-sig", "replace")
    try:
        manifest = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"theme.json 不是合法 JSON：{exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError("theme.json 必须是对象")
    if not str(manifest.get("name", "")).strip():
        raise ValueError("theme.json 缺少 name")
    prefix = candidates[0][: -len("theme.json")].lstrip("./")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    return manifest, prefix


def install_zip(zip_path: Path, uploader_id: int, is_admin: bool = False) -> dict:
    if zip_path.stat().st_size > MAX_ZIP_BYTES:
        raise ValueError("主题包不能超过 8MB")
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise ValueError("不是合法的 ZIP 主题包") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            raise ValueError(f"主题包文件数不能超过 {MAX_FILES}")
        total = sum(i.file_size for i in infos)
        if total > MAX_ZIP_BYTES * 2:
            raise ValueError("主题包解压后体积过大")
        manifest, prefix = _manifest_from_zip(zf)
        raw_slug = str(manifest.get("slug") or (prefix.strip("/").split("/")[0] if prefix else "") or zip_path.stem)
        slug = safe_slug(raw_slug)
        if not slug or slug in ("..", "."):
            raise ValueError("主题 slug 不合法")
        existing = db.one("SELECT * FROM themes WHERE slug=%s", (slug,))
        if existing and int(existing.get("is_builtin") or 0) and slug in ("clean", "deepspace", "paper", "neon"):
            if not is_admin:
                raise ValueError("不能覆盖内置主题，请换一个 slug")
        target = (THEMES_DIR / slug).resolve()
        try:
            target.relative_to(THEMES_DIR.resolve())
        except ValueError as exc:
            raise ValueError("非法主题目录") from exc
        if target.exists() and not is_admin:
            owner = db.one("SELECT uploader_id FROM themes WHERE slug=%s", (slug,))
            if not owner or int(owner.get("uploader_id") or 0) != int(uploader_id):
                raise ValueError("已存在同名主题，请修改 theme.json 里的 slug")
        # Extract into a staging dir first, then swap in.
        staging = THEMES_DIR / f".upload-{slug}-{int(time.time())}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        try:
            for info in infos:
                if info.is_dir():
                    continue
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    continue
                if prefix and name.startswith(prefix):
                    rel = name[len(prefix):]
                elif not prefix:
                    rel = name
                else:
                    continue
                rel = rel.lstrip("./")
                if not rel:
                    continue
                ext = Path(rel).suffix.lower()
                if ext not in ALLOWED_EXT:
                    raise ValueError(f"主题包包含不支持的文件类型：{rel}")
                dest = (staging / rel).resolve()
                try:
                    dest.relative_to(staging.resolve())
                except ValueError:
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(dest, "wb") as out:
                    out.write(src.read())
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
        manifest["slug"] = slug
        colors = manifest.get("colors") if isinstance(manifest.get("colors"), dict) else {}
        colors = {k: str(v) for k, v in colors.items() if str(k).startswith("--") and ";" not in str(v) and "}" not in str(v)}
        manifest["colors"] = colors
        db.execute(
            """INSERT INTO themes (slug, name, version, author, description, config_json, uploader_id, is_builtin)
               VALUES (%s,%s,%s,%s,%s,%s,%s,0)
               ON DUPLICATE KEY UPDATE name=VALUES(name), version=VALUES(version), author=VALUES(author),
                 description=VALUES(description), config_json=VALUES(config_json), uploader_id=VALUES(uploader_id)""",
            (
                slug, str(manifest.get("name", slug))[:100], str(manifest.get("version", "1.0.0"))[:30],
                str(manifest.get("author", ""))[:100], str(manifest.get("description", ""))[:500],
                json.dumps(manifest, ensure_ascii=False), int(uploader_id),
            ),
        )
        return {"slug": slug, "manifest": manifest}


def sync_builtin_themes() -> None:
    THEMES_DIR.mkdir(parents=True, exist_ok=True)
    for d in sorted(THEMES_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        mf = d / "theme.json"
        if not mf.is_file():
            continue
        try:
            manifest = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        slug = safe_slug(manifest.get("slug") or d.name)
        config = json.dumps(manifest, ensure_ascii=False)
        existing = db.one("SELECT id FROM themes WHERE slug=%s", (slug,))
        if existing:
            db.execute(
                "UPDATE themes SET name=%s, version=%s, author=%s, description=%s, config_json=%s, is_builtin=1 WHERE slug=%s",
                (str(manifest.get("name", slug))[:100], str(manifest.get("version", "1.0.0"))[:30],
                 str(manifest.get("author", ""))[:100], str(manifest.get("description", ""))[:500], config, slug),
            )
        else:
            db.execute(
                """INSERT INTO themes (slug, name, version, author, description, config_json, is_builtin)
                   VALUES (%s,%s,%s,%s,%s,%s,1)""",
                (slug, str(manifest.get("name", slug))[:100], str(manifest.get("version", "1.0.0"))[:30],
                 str(manifest.get("author", ""))[:100], str(manifest.get("description", ""))[:500], config),
            )


def list_themes() -> list[dict[str, Any]]:
    rows = db.query("SELECT * FROM themes ORDER BY is_builtin DESC, id ASC")
    active = db.setting("active_theme", "clean")
    out = []
    for r in rows:
        try:
            cfg = json.loads(r.get("config_json") or "{}")
        except Exception:
            cfg = {}
        exists = (THEMES_DIR / r["slug"]).is_dir()
        colors = cfg.get("colors") if isinstance(cfg.get("colors"), dict) else {}
        out.append({
            "slug": r["slug"], "name": cfg.get("name") or r["name"], "version": cfg.get("version") or r["version"],
            "author": cfg.get("author") or r["author"], "description": cfg.get("description") or r["description"],
            "preview": cfg.get("preview") or "",
            "colors": colors,
            "is_active": r["slug"] == active,
            "is_builtin": bool(r.get("is_builtin")),
            "exists": exists,
            "uploader_id": r.get("uploader_id"),
        })
    return out


def active_theme(preferred: str | None = None) -> dict[str, Any]:
    slug = db.setting("active_theme", "clean")
    row = None
    if preferred:
        cand = db.one("SELECT * FROM themes WHERE slug=%s", (preferred,))
        if cand and (THEMES_DIR / cand["slug"]).is_dir():
            row = cand
            slug = cand["slug"]
    if row is None:
        row = db.one("SELECT * FROM themes WHERE slug=%s", (slug,))
    if not row or not (THEMES_DIR / row["slug"]).is_dir():
        row = db.one("SELECT * FROM themes WHERE slug=%s", ("clean",)) or db.one("SELECT * FROM themes ORDER BY id ASC LIMIT 1")
    if not row:
        return {"slug": "clean", "directory": THEMES_DIR / "clean", "config": {}, "css_vars": "", "has_css": False, "has_js": False}
    try:
        cfg = json.loads(row.get("config_json") or "{}")
    except Exception:
        cfg = {}
    colors = cfg.get("colors") if isinstance(cfg.get("colors"), dict) else {}
    css_vars = ";".join(f"{k}:{v}" for k, v in colors.items() if str(k).startswith("--") and ";" not in str(v) and "}" not in str(v))
    d = THEMES_DIR / row["slug"]
    return {
        "slug": row["slug"],
        "name": cfg.get("name") or row.get("name"),
        "directory": d,
        "config": cfg,
        "css_vars": css_vars,
        "has_css": (d / "theme.css").is_file(),
        "has_js": (d / "theme.js").is_file(),
    }


def activate_theme(slug: str) -> None:
    row = db.one("SELECT * FROM themes WHERE slug=%s", (slug,))
    if not row or not (THEMES_DIR / slug).is_dir():
        raise ValueError("主题不存在或文件缺失")
    db.save_setting("active_theme", slug)


def theme_asset(slug: str, rel: str) -> Path | None:
    slug = safe_slug(slug)
    base = (THEMES_DIR / slug).resolve()
    if not base.is_dir():
        return None
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    if target.is_file() and target.suffix.lower() in ALLOWED_EXT:
        return target
    return None