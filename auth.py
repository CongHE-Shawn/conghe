#!/usr/bin/env python3
"""Password hashing helpers for 琮盉."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets

ITERATIONS = 160_000


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, digest = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iters))
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def password_problem(password: str) -> str:
    if not password or len(password) < 8:
        return "密码至少需要 8 位"
    if len(password) > 128:
        return "密码太长了"
    if password.isdigit() or password.isalpha():
        return "密码需要同时包含字母和数字"
    return ""