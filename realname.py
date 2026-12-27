#!/usr/bin/env python3
"""琮盉 · 实名认证与敏感内容可见性."""
from __future__ import annotations

import re

import db

STATUS_LABELS = {"none": "未认证", "": "未认证", "pending": "审核中", "approved": "已实名", "rejected": "未通过"}


def status_of(user: dict | None) -> str:
    if not user:
        return "none"
    st = (user.get("realname_status") or "none").strip()
    return st if st in ("none", "pending", "approved", "rejected") else "none"


def is_admin(user: dict | None) -> bool:
    return bool(user) and user.get("role") == "admin"


def is_verified(user: dict | None) -> bool:
    """管理员天然可信；普通用户需实名认证审核通过。"""
    return is_admin(user) or status_of(user) == "approved"


def latest_request(uid: int) -> dict | None:
    return db.one("SELECT * FROM realname_requests WHERE user_id=%s ORDER BY id DESC LIMIT 1", (int(uid),))


def submit_request(uid: int, real_name: str, contact: str, note: str = "") -> tuple[bool, str]:
    real_name = re.sub(r"\s+", " ", (real_name or "")).strip()
    contact = re.sub(r"\s+", " ", (contact or "")).strip()
    note = (note or "").strip()[:300]
    if len(real_name) < 2 or len(real_name) > 30:
        return False, "请填写 2–30 个字的真实姓名"
    if not re.fullmatch(r"[0-9A-Za-z@._+\-\u4e00-\u9fff]{5,120}", contact):
        return False, "请填写有效的联系方式（手机号 / 邮箱 / 微信号），5–120 位"
    row = db.one("SELECT realname_status FROM users WHERE id=%s", (int(uid),))
    if not row:
        return False, "用户不存在"
    st = row.get("realname_status") or "none"
    if st == "approved":
        return False, "你已经通过实名认证，无需重复申请"
    if st == "pending":
        return False, "你的实名认证申请正在审核中，请耐心等待站长处理"
    db.execute(
        "INSERT INTO realname_requests (user_id, real_name, contact, note, status) VALUES (%s,%s,%s,%s,'pending')",
        (int(uid), real_name, contact, note),
    )
    db.execute("UPDATE users SET realname_status='pending', realname_name=%s WHERE id=%s", (real_name, int(uid)))
    return True, "申请已提交，站长审核通过后即可查看敏感内容"


def review_request(req_id: int, action: str, admin_id: int, admin_note: str = "") -> tuple[bool, str, int]:
    """action: approve/reject；返回 (ok, message, user_id)."""
    req = db.one("SELECT * FROM realname_requests WHERE id=%s", (int(req_id),))
    if not req:
        return False, "申请不存在", 0
    uid = int(req["user_id"])
    if req.get("status") != "pending":
        return False, "这条申请已经处理过了", uid
    note = (admin_note or "").strip()[:300]
    if action == "approve":
        db.execute("UPDATE realname_requests SET status='approved', admin_note=%s, reviewed_by=%s, reviewed_at=NOW() WHERE id=%s", (note, int(admin_id), int(req_id)))
        db.execute("UPDATE users SET realname_status='approved', realname_name=%s WHERE id=%s", (req.get("real_name") or "", uid))
        return True, "已通过，对方现在可以查看敏感内容", uid
    if action == "reject":
        db.execute("UPDATE realname_requests SET status='rejected', admin_note=%s, reviewed_by=%s, reviewed_at=NOW() WHERE id=%s", (note or "未通过站长审核", int(admin_id), int(req_id)))
        db.execute("UPDATE users SET realname_status='rejected' WHERE id=%s", (uid,))
        return True, "已驳回该实名认证申请", uid
    return False, "未知操作", uid
