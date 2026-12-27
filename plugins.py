#!/usr/bin/env python3
"""Plugin system for 琮盉: hooks (filters/actions), routes and ZIP installs."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
import time
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

import db

BASE_DIR = Path(__file__).resolve().parent
PLUGINS_DIR = BASE_DIR / "plugins"
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

ALLOWED_EXT = {".py", ".json", ".css", ".js", ".html", ".md", ".txt", ".png", ".jpg", ".jpeg", ".svg", ".woff", ".woff2"}
MAX_ZIP_BYTES = 4 * 1024 * 1024
MAX_FILES = 80


class PluginAPI:
    def __init__(self, slug: str):
        self.slug = slug
        self.filters: dict[str, list[tuple[int, Callable]]] = defaultdict(list)
        self.routes: dict[str, Callable] = {}

    def add_filter(self, name: str, fn: Callable, priority: int = 10) -> None:
        self.filters[name].append((int(priority), fn))

    def add_action(self, name: str, fn: Callable, priority: int = 10) -> None:
        self.filters[name].append((int(priority), fn))

    def add_route(self, path: str, fn: Callable) -> None:
        if path.startswith("/"):
            self.routes[path] = fn


_loaded: dict[str, dict[str, Any]] = {}
_loaded_at = 0.0


def safe_slug(value: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", (value or "").strip().lower()).strip("-")
    return s[:50] or "plugin"


def sync_plugins() -> None:
    PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    for d in sorted(PLUGINS_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        mf = d / "plugin.json"
        if not mf.is_file():
            continue
        try:
            manifest = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        slug = safe_slug(manifest.get("slug") or d.name)
        is_builtin = 1 if manifest.get("builtin") else 0
        cfg = json.dumps(manifest, ensure_ascii=False)
        existing = db.one("SELECT id FROM plugins WHERE slug=%s", (slug,))
        if existing:
            db.execute(
                "UPDATE plugins SET name=%s, version=%s, author=%s, description=%s, config_json=%s, is_builtin=%s WHERE slug=%s",
                (str(manifest.get("name", slug))[:100], str(manifest.get("version", "1.0.0"))[:30],
                 str(manifest.get("author", ""))[:100], str(manifest.get("description", ""))[:500], cfg, is_builtin, slug),
            )
        else:
            db.execute(
                """INSERT INTO plugins (slug, name, version, author, description, enabled, config_json, is_builtin)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (slug, str(manifest.get("name", slug))[:100], str(manifest.get("version", "1.0.0"))[:30],
                 str(manifest.get("author", ""))[:100], str(manifest.get("description", ""))[:500],
                 1 if manifest.get("default_enabled") else 0, cfg, is_builtin),
            )


def load_plugins(force: bool = False) -> None:
    global _loaded, _loaded_at
    if _loaded and not force and time.time() - _loaded_at < 20:
        return
    sync_plugins()
    rows = db.query("SELECT * FROM plugins WHERE enabled=1 ORDER BY id ASC")
    loaded: dict[str, dict[str, Any]] = {}
    for row in rows:
        slug = row["slug"]
        d = PLUGINS_DIR / slug
        entry = d / "plugin.py"
        if not entry.is_file():
            continue
        try:
            api = PluginAPI(slug)
            spec = importlib.util.spec_from_file_location(f"conghe_plugin_{slug.replace('-', '_')}", entry)
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            register = getattr(module, "register", None)
            if callable(register):
                register(api)
            loaded[slug] = {"api": api, "row": row, "dir": d}
        except Exception as exc:  # noqa: BLE001
            print(f"[plugin:{slug}] load failed: {exc}", flush=True)
    _loaded = loaded
    _loaded_at = time.time()


def loaded_plugins() -> dict[str, dict[str, Any]]:
    load_plugins()
    return _loaded


def apply_filter(name: str, value: Any, **ctx: Any) -> Any:
    load_plugins()
    hooks = []
    for slug, item in _loaded.items():
        for prio, fn in item["api"].filters.get(name, []):
            hooks.append((prio, slug, fn))
    hooks.sort(key=lambda x: x[0])
    for _prio, _slug, fn in hooks:
        try:
            res = fn(value, **ctx)
            if res is not None:
                value = res
        except Exception as exc:  # noqa: BLE001
            print(f"[plugin filter:{name}] failed: {exc}", flush=True)
    return value


def do_action(name: str, **ctx: Any) -> None:
    apply_filter(name, None, **ctx)


def sidebar_widgets(**ctx: Any) -> list[str]:
    return apply_filter("sidebar_widgets", [], **ctx) or []


def run_route(path: str, ctx: dict[str, Any]):
    load_plugins()
    for slug, item in _loaded.items():
        fn = item["api"].routes.get(path)
        if fn:
            try:
                return fn(ctx)
            except Exception as exc:  # noqa: BLE001
                return 500, {"Content-Type": "text/plain; charset=utf-8"}, f"plugin {slug} route error: {exc}".encode()
    return None


def install_zip(zip_path: Path, uploader_id: int, is_admin: bool = False) -> dict:
    if not is_admin:
        raise ValueError("只有管理员可以上传安装插件")
    if zip_path.stat().st_size > MAX_ZIP_BYTES:
        raise ValueError("插件包不能超过 4MB")
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise ValueError("不是合法的 ZIP 插件包") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            raise ValueError("插件包文件数过多")
        names = zf.namelist()
        mf_names = [n for n in names if n.lower().endswith("plugin.json") and n.count("/") <= 1]
        if not mf_names:
            raise ValueError("插件包缺少 plugin.json")
        mf_names.sort(key=len)
        prefix = mf_names[0][: -len("plugin.json")].lstrip("./")
        if prefix and not prefix.endswith("/"):
            prefix += "/"
        try:
            manifest = json.loads(zf.read(mf_names[0]).decode("utf-8-sig", "replace"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"plugin.json 不合法：{exc}") from exc
        slug = safe_slug(str(manifest.get("slug") or prefix.strip("/").split("/")[0] or zip_path.stem))
        target = (PLUGINS_DIR / slug).resolve()
        try:
            target.relative_to(PLUGINS_DIR.resolve())
        except ValueError as exc:
            raise ValueError("非法插件目录") from exc
        staging = PLUGINS_DIR / f".upload-{slug}-{int(time.time())}"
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
                if Path(rel).suffix.lower() not in ALLOWED_EXT:
                    raise ValueError(f"插件包含不支持的文件类型：{rel}")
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
        if not (staging / "plugin.py").is_file():
            shutil.rmtree(staging, ignore_errors=True)
            raise ValueError("插件包缺少 plugin.py")
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
        manifest["slug"] = slug
        manifest["builtin"] = False
        db.execute(
            """INSERT INTO plugins (slug, name, version, author, description, enabled, config_json, is_builtin, uploader_id)
               VALUES (%s,%s,%s,%s,%s,0,%s,0,%s)
               ON DUPLICATE KEY UPDATE name=VALUES(name), version=VALUES(version), author=VALUES(author),
                 description=VALUES(description), config_json=VALUES(config_json), uploader_id=VALUES(uploader_id)""",
            (slug, str(manifest.get("name", slug))[:100], str(manifest.get("version", "1.0.0"))[:30],
             str(manifest.get("author", ""))[:100], str(manifest.get("description", ""))[:500],
             json.dumps(manifest, ensure_ascii=False), int(uploader_id)),
        )
        load_plugins(force=True)
        return {"slug": slug, "manifest": manifest}


def toggle_plugin(slug: str, enabled: bool) -> None:
    db.execute("UPDATE plugins SET enabled=%s WHERE slug=%s", (1 if enabled else 0, slug))
    load_plugins(force=True)