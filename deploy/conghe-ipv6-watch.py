#!/usr/bin/env python3
"""琮盉 IPv6 地址监视器 + DDNS / 发现地址发布.

每 60 秒读取默认 IPv6 路由出口网卡上的公网（scope global）IPv6 地址，写入
conghe/.state/server_ipv6.json，供 /api/v1/server-info 与 App 自动发现最新地址。

地址变化时（或首次配置后）执行：
  1. DDNS：读取 deploy/ddns.json（或环境变量 CONGHE_DDNS_URL），支持
     - duckdns   : 更新 <domain>.duckdns.org 的 AAAA 记录
     - cloudflare: 更新 zone 内指定 AAAA 记录（api_token + zone_id + record_name）
     - generic   : GET 任意含 {ipv6} 占位的更新 URL
  2. 发现 JSON：把 {"ok":true,"url":"...","ipv6":"..."} PUT/POST 到
     discovery_url（如 GitHub 仓库内的 raw 文件通过 API 更新、自建 JSON 服务、
     对象存储预签名 URL 等），App 在默认地址连不上时自动拉取并切换。

用法:
  /usr/bin/python3 deploy/conghe-ipv6-watch.py            # 常驻，每 60s 检查一次
  /usr/bin/python3 deploy/conghe-ipv6-watch.py --once     # 只检查一次
  /usr/bin/python3 deploy/conghe-ipv6-watch.py --once --force-ddns
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / ".state"
STATE_FILE = STATE_DIR / "server_ipv6.json"
TXT_FILE = STATE_DIR / "server_ipv6.txt"
DDNS_CONFIG = Path(os.environ.get("CONGHE_DDNS_CONFIG", str(ROOT / "deploy" / "ddns.json")))
CST = timezone(timedelta(hours=8))
IP_BIN = shutil.which("ip") or shutil.which("ip", path="/usr/sbin:/sbin:/usr/bin:/bin") or "ip"
UA = {"User-Agent": "conghe-ipv6-watch/1.1"}


def _run(args: list[str]) -> str:
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=5)
        return out.stdout or ""
    except Exception:
        return ""


def _default_iface() -> str:
    out = _run([IP_BIN, "-6", "route", "show", "default"])
    m = re.search(r"\bdev\s+(\S+)", out)
    if m:
        return m.group(1)
    out = _run([IP_BIN, "-6", "route", "get", "2400:3200::1"])
    m = re.search(r"\bdev\s+(\S+)", out)
    return m.group(1) if m else ""


def _global_ipv6(iface: str) -> tuple[str, int]:
    if iface:
        out = _run([IP_BIN, "-6", "-o", "addr", "show", "dev", iface, "scope", "global"])
        m = re.search(r"inet6\s+([0-9a-fA-F:]+)/(\d+)", out)
        if m:
            return m.group(1), int(m.group(2))
    out = _run([IP_BIN, "-6", "-o", "addr", "show", "scope", "global"])
    for m in re.finditer(r"\d+:\s+(\S+)\s+inet6\s+([0-9a-fA-F:]+)/(\d+)", out):
        addr = m.group(2)
        if addr.startswith("fd7a:115c:a1e0"):
            continue
        return addr, int(m.group(3))
    return "", 0


def _public_ipv6_probe() -> str:
    try:
        req = urllib.request.Request("https://api64.ipify.org", headers=UA)
        with urllib.request.urlopen(req, timeout=5) as resp:
            val = resp.read().decode("utf-8", "replace").strip()
        return val if re.fullmatch(r"[0-9a-fA-F:]{6,45}", val) else ""
    except Exception:
        return ""


def _http(method: str, url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 10) -> tuple[int, str]:
    h = dict(UA)
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")[:4000]
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        return exc.code, body
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc)


def _load_config() -> dict:
    cfg: dict = {}
    try:
        if DDNS_CONFIG.exists():
            raw = json.loads(DDNS_CONFIG.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
    except Exception as exc:  # noqa: BLE001
        print(f"ddns config error: {exc}", file=sys.stderr, flush=True)
    # 环境变量覆盖
    if os.environ.get("CONGHE_DDNS_URL"):
        cfg["ddns_url"] = os.environ["CONGHE_DDNS_URL"]
    if os.environ.get("CONGHE_DISCOVERY_URL"):
        cfg["discovery_url"] = os.environ["CONGHE_DISCOVERY_URL"]
    if os.environ.get("CONGHE_DISCOVERY_TOKEN"):
        cfg["discovery_token"] = os.environ["CONGHE_DISCOVERY_TOKEN"]
    if os.environ.get("CONGHE_PUBLIC_HOST"):
        cfg["public_host"] = os.environ["CONGHE_PUBLIC_HOST"]
    return cfg


def _notify_ddns(ipv6: str, cfg: dict) -> dict:
    """执行 DDNS 更新，返回 {ok,msg,public_url}。"""
    provider = str(cfg.get("provider") or "").strip().lower()
    tpl = str(cfg.get("ddns_url") or os.environ.get("CONGHE_DDNS_URL", "")).strip()
    public_url = str(cfg.get("public_url") or "").strip()

    if provider == "duckdns":
        domain = str(cfg.get("domain", "")).strip().lstrip(".")
        token = str(cfg.get("token", "")).strip()
        if not domain or not token:
            return {"ok": False, "msg": "duckdns 缺少 domain/token", "public_url": public_url}
        q = urllib.parse.urlencode({"domains": domain, "token": token, "ipv6": ipv6, "verbose": "true"})
        code, body = _http("GET", f"https://www.duckdns.org/update?{q}&ip=", timeout=12)
        ok = code == 200 and "OK" in body.upper()
        if not public_url:
            public_url = f"http://{domain}.duckdns.org:8899"
        return {"ok": ok, "msg": f"duckdns {code} {body.strip()[:40]}", "public_url": public_url}

    if provider == "cloudflare":
        token = str(cfg.get("api_token", "")).strip()
        zone_id = str(cfg.get("zone_id", "")).strip()
        name = str(cfg.get("record_name", "")).strip()
        if not token or not zone_id or not name:
            return {"ok": False, "msg": "cloudflare 缺少 api_token/zone_id/record_name", "public_url": public_url}
        hdr = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        record_id = str(cfg.get("record_id", "")).strip()
        if not record_id:
            q = urllib.parse.urlencode({"type": "AAAA", "name": name})
            code, body = _http("GET", f"https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records?{q}", headers=hdr)
            try:
                res = json.loads(body)
                record_id = (res.get("result") or [{}])[0].get("id", "") if res.get("success") else ""
            except Exception:
                record_id = ""
            if not record_id:
                return {"ok": False, "msg": f"cloudflare 查记录失败 {code}", "public_url": public_url}
        payload = json.dumps({"type": "AAAA", "name": name, "content": ipv6, "ttl": int(cfg.get("ttl", 60)), "proxied": False}).encode()
        code, body = _http("PATCH", f"https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records/{record_id}", payload, hdr, timeout=12)
        ok = code == 200 and '"success":true' in body.replace(" ", "")
        if not public_url:
            public_url = f"http://{name}:8899"
        return {"ok": ok, "msg": f"cloudflare {code}", "public_url": public_url}

    if tpl or provider == "generic":
        url = (tpl or str(cfg.get("url", ""))).strip()
        if not url:
            return {"ok": False, "msg": "generic 缺少 url/ddns_url", "public_url": public_url}
        url = url.replace("{ipv6}", urllib.parse.quote(ipv6, safe=""))
        method = str(cfg.get("method", "GET")).upper()
        code, body = _http(method, url, timeout=12)
        ok = 200 <= code < 300
        if not public_url and cfg.get("public_host"):
            public_url = f"http://{cfg['public_host']}:8899"
        return {"ok": ok, "msg": f"ddns {code} {body.strip()[:30]}" if code else f"ddns error: {body[:60]}", "public_url": public_url}

    if cfg.get("public_host"):
        return {"ok": True, "msg": "public_host", "public_url": f"http://{cfg['public_host']}:8899"}
    return {"ok": False, "msg": "", "public_url": public_url}


def _publish_discovery(ipv6: str, public_url: str, cfg: dict, now: str) -> str:
    url = str(cfg.get("discovery_url") or "").strip()
    if not url:
        return ""
    payload = {
        "ok": True,
        "name": "琮盉",
        "url": public_url or (f"http://[{ipv6}]:8899" if ipv6 else ""),
        "ipv6": ipv6,
        "updated_at": now,
    }
    headers = {"Content-Type": "application/json"}
    token = str(cfg.get("discovery_token") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if isinstance(cfg.get("discovery_headers"), dict):
        headers.update({str(k): str(v) for k, v in cfg["discovery_headers"].items()})
    method = str(cfg.get("discovery_method") or ("PUT" if token else "POST")).upper()
    code, body = _http(method, url, json.dumps(payload, ensure_ascii=False).encode(), headers, timeout=12)
    return f"discovery {code}" if 200 <= code < 300 else f"discovery error {code} {body[:80]}"


def _github_discovery_url(cfg: dict) -> str:
    repo = str(cfg.get("github_repo") or "").strip().strip("/")
    if not repo or "/" not in repo:
        return ""
    path = str(cfg.get("github_path") or "conghe-discovery.json").strip().lstrip("/")
    branch = str(cfg.get("github_branch") or "main").strip()
    return f"https://api.github.com/repos/{repo}/contents/{urllib.parse.quote(path)}?ref={urllib.parse.quote(branch)}"


def _publish_github_discovery(ipv6: str, public_url: str, cfg: dict, now: str) -> tuple[bool, str, str]:
    """用 GitHub Contents API 更新仓库里的发现 JSON；返回 (ok, msg, discovery_url)."""
    token = str(cfg.get("github_token") or "").strip()
    repo = str(cfg.get("github_repo") or "").strip().strip("/")
    path = str(cfg.get("github_path") or "conghe-discovery.json").strip().lstrip("/")
    branch = str(cfg.get("github_branch") or "main").strip()
    raw_url = _github_discovery_url(cfg)
    if not token or not repo or "/" not in repo:
        return False, "github 缺少 github_token/github_repo", raw_url
    api_base = str(cfg.get("github_api_base") or "https://api.github.com").rstrip("/")
    contents_url = f"{api_base}/repos/{repo}/contents/{urllib.parse.quote(path)}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    sha = ""
    code, body = _http("GET", f"{contents_url}?ref={urllib.parse.quote(branch)}", headers=headers, timeout=12)
    if code == 200:
        try:
            sha = str(json.loads(body).get("sha") or "")
        except Exception:
            sha = ""
    elif code not in (404, 0):
        return False, f"github get {code} {body[:60]}", raw_url
    payload_obj = {
        "ok": True,
        "name": "琮盉",
        "url": public_url or (f"http://[{ipv6}]:8899" if ipv6 else ""),
        "ipv6": ipv6,
        "updated_at": now,
    }
    content = base64.b64encode(json.dumps(payload_obj, ensure_ascii=False, indent=2).encode("utf-8")).decode("ascii")
    put = {
        "message": f"chore: update conghe discovery {ipv6[:18]}… {now}",
        "content": content,
        "branch": branch,
    }
    if sha:
        put["sha"] = sha
    code, body = _http("PUT", contents_url, json.dumps(put, ensure_ascii=False).encode("utf-8"), headers, timeout=15)
    if 200 <= code < 300:
        # 通知 jsDelivr 刷新 CDN 缓存（失败不影响 GitHub 已更新）
        try:
            purge_url = f"https://purge.jsdelivr.net/gh/{repo}@{branch}/{urllib.parse.quote(path)}"
            req2 = urllib.request.Request(purge_url, headers={"User-Agent": "conghe-ipv6-watch"})
            urllib.request.urlopen(req2, timeout=10).read()
        except Exception:
            pass
        return True, f"github {code}", raw_url
    return False, f"github put {code} {body[:80]}", raw_url


def _read_old() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def check_once(verbose: bool = False, force_ddns: bool = False) -> dict:
    iface = _default_iface()
    addr, prefix = _global_ipv6(iface)
    if not addr and os.environ.get("CONGHE_IPV6_PROBE") == "1":
        addr = _public_ipv6_probe()
    old = _read_old()
    cfg = _load_config()
    now = datetime.now(CST).isoformat(timespec="seconds")
    changed = bool(addr) and addr != old.get("ipv6")

    ddns_info = {"ok": False, "msg": str(old.get("ddns_msg", "")), "public_url": str(old.get("public_url", ""))}
    publish_msg = str(old.get("discovery", ""))
    public_url = str(cfg.get("public_url") or "").strip()

    need_ddns = bool(addr) and (changed or force_ddns or not old.get("ddns_ok") or not old.get("public_url"))
    if need_ddns and (cfg.get("provider") or cfg.get("ddns_url") or cfg.get("url") or cfg.get("public_host")):
        ddns_info = _notify_ddns(addr, cfg)
        if ddns_info.get("public_url"):
            public_url = ddns_info["public_url"]
    elif old.get("public_url"):
        public_url = old["public_url"]

    discovery_url = str(cfg.get("discovery_url") or "").strip()
    gh_mode = bool(cfg.get("github_repo") and cfg.get("github_token")) and str(cfg.get("discovery_provider") or "github").lower() == "github" and not discovery_url
    gh_raw = _github_discovery_url(cfg) if gh_mode else ""
    if not discovery_url and gh_raw:
        discovery_url = gh_raw
    need_publish = bool(addr) and bool(discovery_url) and (
        changed or force_ddns or old.get("discovered_ipv6") != addr
        or old.get("discovered_url") != (public_url or f"http://[{addr}]:8899")
        or old.get("discovery_url") != discovery_url
        or (gh_mode and not str(old.get("discovery", "")).startswith("github 2"))
    )
    if need_publish:
        if gh_mode:
            ok_gh, msg_gh, _gh_url = _publish_github_discovery(addr, public_url or f"http://[{addr}]:8899", cfg, now)
            publish_msg = msg_gh
        else:
            publish_msg = _publish_discovery(addr, public_url or f"http://[{addr}]:8899", cfg, now)

    data = {
        "ok": bool(addr),
        "ipv6": addr,
        "prefix_len": prefix,
        "interface": iface,
        "url": f"http://[{addr}]:8899" if addr else "",
        "public_url": public_url,
        "discovery_url": discovery_url,
        "ddns_ok": bool(ddns_info.get("ok")),
        "ddns_msg": ddns_info.get("msg", ""),
        "discovery": publish_msg,
        "updated_at": now,
        "changed_at": now if changed else old.get("changed_at", now if addr else ""),
        "changed": changed,
    }
    if need_publish and ((gh_mode and publish_msg.startswith("github 2")) or (not gh_mode and publish_msg.startswith("discovery ") and "error" not in publish_msg)):
        data["discovered_ipv6"] = addr
        data["discovered_url"] = public_url or f"http://[{addr}]:8899"
    else:
        if old.get("discovered_ipv6"):
            data["discovered_ipv6"] = old["discovered_ipv6"]
        if old.get("discovered_url"):
            data["discovered_url"] = old["discovered_url"]
    if changed and old.get("ipv6"):
        data["previous"] = old.get("ipv6")
    elif old.get("previous"):
        data["previous"] = old.get("previous")

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)
    if addr:
        try:
            TXT_FILE.write_text(addr + "\n", encoding="utf-8")
        except OSError:
            pass
    if verbose:
        print(json.dumps(data, ensure_ascii=False))
    return data


def main() -> int:
    ap = argparse.ArgumentParser(description="琮盉 IPv6 地址监视器 + DDNS / 发现地址发布")
    ap.add_argument("--once", action="store_true", help="检查一次后退出")
    ap.add_argument("--force-ddns", action="store_true", help="强制触发一次 DDNS 与发现地址发布")
    ap.add_argument("--interval", type=int, default=int(os.environ.get("CONGHE_IPV6_INTERVAL", "60")))
    args = ap.parse_args()
    if args.once:
        check_once(verbose=True, force_ddns=args.force_ddns)
        return 0
    last_log = ""
    while True:
        try:
            d = check_once(force_ddns=False)
            line = f"{d['updated_at']} iface={d['interface']} ipv6={d['ipv6'] or '-'} changed={d['changed']} ddns={d.get('ddns_msg') or '-'} pub={d.get('discovery') or '-'}"
            if d["changed"] or line[:16] != last_log[:16]:
                print(line, flush=True)
                last_log = line
        except Exception as exc:  # noqa: BLE001
            print(f"ipv6-watch error: {exc}", file=sys.stderr, flush=True)
        time.sleep(max(10, args.interval))


if __name__ == "__main__":
    sys.exit(main())
