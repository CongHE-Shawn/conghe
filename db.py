#!/usr/bin/env python3
"""MySQL layer for 琮盉 (CONGHE)."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
VENDOR_DIR = BASE_DIR / "vendor"
if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

import pymysql
from pymysql.cursors import DictCursor

CONFIG = json.loads((BASE_DIR / "config.json").read_text(encoding="utf-8"))
DB_CFG = CONFIG["db"]
DB_NAME = DB_CFG["database"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INT AUTO_INCREMENT PRIMARY KEY,
  username VARCHAR(40) NOT NULL UNIQUE,
  email VARCHAR(120) NOT NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,
  display_name VARCHAR(60) NOT NULL,
  bio VARCHAR(500) NOT NULL DEFAULT '',
  avatar VARCHAR(255) NOT NULL DEFAULT '',
  banner VARCHAR(255) NOT NULL DEFAULT '',
  is_ai TINYINT NOT NULL DEFAULT 0,
  theme VARCHAR(80) NOT NULL DEFAULT '',
  role VARCHAR(20) NOT NULL DEFAULT 'user',
  status VARCHAR(20) NOT NULL DEFAULT 'active',
  realname_status VARCHAR(20) NOT NULL DEFAULT 'none',
  realname_name VARCHAR(60) NOT NULL DEFAULT '',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_login_at DATETIME NULL,
  KEY idx_users_role (role)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sessions (
  token VARCHAR(64) PRIMARY KEY,
  user_id INT NOT NULL,
  csrf_token VARCHAR(64) NOT NULL,
  ip VARCHAR(64) NOT NULL DEFAULT '',
  user_agent VARCHAR(255) NOT NULL DEFAULT '',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  expires_at DATETIME NOT NULL,
  KEY idx_sessions_user (user_id),
  KEY idx_sessions_exp (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS categories (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(60) NOT NULL,
  slug VARCHAR(60) NOT NULL UNIQUE,
  description VARCHAR(255) NOT NULL DEFAULT '',
  color VARCHAR(20) NOT NULL DEFAULT '#42e8ff',
  sort_order INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS posts (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  category_id INT NULL,
  title VARCHAR(200) NOT NULL,
  slug VARCHAR(190) NOT NULL UNIQUE,
  excerpt VARCHAR(500) NOT NULL DEFAULT '',
  content LONGTEXT NOT NULL,
  cover VARCHAR(255) NOT NULL DEFAULT '',
  status VARCHAR(20) NOT NULL DEFAULT 'pending',
  review_status VARCHAR(30) NOT NULL DEFAULT 'pending',
  review_note VARCHAR(500) NOT NULL DEFAULT '',
  views INT NOT NULL DEFAULT 0,
  is_pinned TINYINT NOT NULL DEFAULT 0,
  allow_comments TINYINT NOT NULL DEFAULT 1,
  kind VARCHAR(20) NOT NULL DEFAULT 'article',
  quote_post_id INT NULL,
  is_sensitive TINYINT NOT NULL DEFAULT 0,
  media_url VARCHAR(255) NOT NULL DEFAULT '',
  media_type VARCHAR(20) NOT NULL DEFAULT '',
  poll_json LONGTEXT NULL,
  poll_ends_at DATETIME NULL,
  reply_policy VARCHAR(20) NOT NULL DEFAULT 'everyone',
  scheduled_at DATETIME NULL,
  edited_at DATETIME NULL,
  edit_count INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  published_at DATETIME NULL,
  KEY idx_posts_user (user_id),
  KEY idx_posts_status (status, published_at),
  KEY idx_posts_category (category_id),
  KEY idx_posts_pinned (is_pinned, published_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS tags (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(60) NOT NULL,
  slug VARCHAR(60) NOT NULL UNIQUE,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS post_tags (
  post_id INT NOT NULL,
  tag_id INT NOT NULL,
  PRIMARY KEY (post_id, tag_id),
  KEY idx_post_tags_tag (tag_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS attachments (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  post_id INT NULL,
  stored_name VARCHAR(255) NOT NULL,
  original_name VARCHAR(255) NOT NULL,
  mime VARCHAR(120) NOT NULL DEFAULT 'application/octet-stream',
  ext VARCHAR(20) NOT NULL DEFAULT '',
  size BIGINT NOT NULL DEFAULT 0,
  download_count INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_attachments_post (post_id),
  KEY idx_attachments_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS comments (
  id INT AUTO_INCREMENT PRIMARY KEY,
  post_id INT NOT NULL,
  user_id INT NOT NULL,
  parent_id INT NULL,
  content TEXT NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'pending',
  review_note VARCHAR(255) NOT NULL DEFAULT '',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_comments_post (post_id, status),
  KEY idx_comments_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS likes (
  post_id INT NOT NULL,
  user_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (post_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS follows (
  follower_id INT NOT NULL,
  following_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (follower_id, following_id),
  KEY idx_follows_following (following_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS conversations (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_a INT NOT NULL,
  user_b INT NOT NULL,
  conv_status VARCHAR(20) NOT NULL DEFAULT 'inbox',
  request_by INT NULL,
  accepted_at DATETIME NULL,
  last_message_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_conv_pair (user_a, user_b),
  KEY idx_conv_status (conv_status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS messages (
  id INT AUTO_INCREMENT PRIMARY KEY,
  conversation_id INT NOT NULL,
  sender_id INT NOT NULL,
  recipient_id INT NOT NULL,
  content TEXT NOT NULL,
  media_url VARCHAR(255) NOT NULL DEFAULT '',
  media_type VARCHAR(20) NOT NULL DEFAULT '',
  media_name VARCHAR(160) NOT NULL DEFAULT '',
  read_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_messages_conv (conversation_id, created_at),
  KEY idx_messages_recipient (recipient_id, read_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS themes (
  id INT AUTO_INCREMENT PRIMARY KEY,
  slug VARCHAR(80) NOT NULL UNIQUE,
  name VARCHAR(100) NOT NULL,
  version VARCHAR(30) NOT NULL DEFAULT '1.0.0',
  author VARCHAR(100) NOT NULL DEFAULT '',
  description VARCHAR(500) NOT NULL DEFAULT '',
  config_json LONGTEXT NOT NULL,
  uploader_id INT NULL,
  is_builtin TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS plugins (
  id INT AUTO_INCREMENT PRIMARY KEY,
  slug VARCHAR(80) NOT NULL UNIQUE,
  name VARCHAR(100) NOT NULL,
  version VARCHAR(30) NOT NULL DEFAULT '1.0.0',
  author VARCHAR(100) NOT NULL DEFAULT '',
  description VARCHAR(500) NOT NULL DEFAULT '',
  enabled TINYINT NOT NULL DEFAULT 0,
  config_json LONGTEXT NOT NULL,
  is_builtin TINYINT NOT NULL DEFAULT 1,
  uploader_id INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS settings (
  k VARCHAR(80) PRIMARY KEY,
  v LONGTEXT NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


CREATE TABLE IF NOT EXISTS bookmarks (
  user_id INT NOT NULL,
  post_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, post_id),
  KEY idx_bookmarks_post (post_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS reposts (
  user_id INT NOT NULL,
  post_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, post_id),
  KEY idx_reposts_post (post_id),
  KEY idx_reposts_time (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS ai_authors (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL UNIQUE,
  owner_id INT NULL,
  name VARCHAR(80) NOT NULL DEFAULT '',
  persona VARCHAR(1500) NOT NULL DEFAULT '',
  provider VARCHAR(20) NOT NULL DEFAULT 'ollama',
  base_url VARCHAR(255) NOT NULL DEFAULT 'http://127.0.0.1:11434',
  api_key VARCHAR(500) NOT NULL DEFAULT '',
  model VARCHAR(120) NOT NULL DEFAULT 'huihui_ai/qwen3-abliterated:0.6b',
  category_id INT NULL,
  auto_publish TINYINT NOT NULL DEFAULT 1,
  is_sensitive TINYINT NOT NULL DEFAULT 0,
  video_enabled TINYINT NOT NULL DEFAULT 1,
  video_every INT NOT NULL DEFAULT 3,
  enabled TINYINT NOT NULL DEFAULT 1,
  interval_hours INT NOT NULL DEFAULT 12,
  next_run_at DATETIME NULL,
  last_run_at DATETIME NULL,
  last_error VARCHAR(500) NOT NULL DEFAULT '',
  is_builtin TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_ai_due (enabled, next_run_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS realname_requests (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  real_name VARCHAR(60) NOT NULL,
  contact VARCHAR(120) NOT NULL,
  note VARCHAR(300) NOT NULL DEFAULT '',
  status VARCHAR(20) NOT NULL DEFAULT 'pending',
  admin_note VARCHAR(300) NOT NULL DEFAULT '',
  reviewed_by INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  reviewed_at DATETIME NULL,
  KEY idx_rn_user (user_id, status),
  KEY idx_rn_status (status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS notifications (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  actor_id INT NULL,
  type VARCHAR(30) NOT NULL DEFAULT 'system',
  text VARCHAR(300) NOT NULL,
  url VARCHAR(255) NOT NULL DEFAULT '',
  is_read TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_notifications_user (user_id, is_read)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS blocks (
  blocker_id INT NOT NULL,
  blocked_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (blocker_id, blocked_id),
  KEY idx_blocks_blocked (blocked_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS mutes (
  muter_id INT NOT NULL,
  muted_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (muter_id, muted_id),
  KEY idx_mutes_muted (muted_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS muted_words (
  user_id INT NOT NULL,
  word VARCHAR(60) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, word)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS poll_votes (
  post_id INT NOT NULL,
  user_id INT NOT NULL,
  option_idx INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (post_id, user_id),
  KEY idx_poll_votes_post (post_id, option_idx)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS feed_impressions (
  user_id INT NOT NULL,
  post_id INT NOT NULL,
  shown_count INT NOT NULL DEFAULT 1,
  last_shown_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, post_id),
  KEY idx_feed_impressions_time (user_id, last_shown_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pinned_views (
  user_id INT NOT NULL,
  post_id INT NOT NULL,
  viewed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, post_id),
  KEY idx_pinned_views_post (post_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

_settings_cache: dict[str, str] = {}
_settings_cache_at = 0.0


def connect(with_db: bool = True):
    kwargs: dict[str, Any] = {
        "host": DB_CFG.get("host", "127.0.0.1"),
        "port": int(DB_CFG.get("port", 3306)),
        "user": DB_CFG.get("user", "root"),
        "password": DB_CFG.get("password", ""),
        "charset": DB_CFG.get("charset", "utf8mb4"),
        "cursorclass": DictCursor,
        "autocommit": True,
        "connect_timeout": 5,
        "read_timeout": 30,
        "write_timeout": 30,
        "init_command": "SET time_zone = '+08:00'",
    }
    if with_db:
        kwargs["database"] = DB_NAME
    return pymysql.connect(**kwargs)


def ensure_schema() -> None:
    with connect(with_db=False) as c:
        with c.cursor() as cur:
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    with connect() as c:
        with c.cursor() as cur:
            for stmt in [x.strip() for x in SCHEMA.split(";") if x.strip()]:
                cur.execute(stmt)
            def ensure_column(table: str, column: str, ddl: str) -> None:
                cur.execute(f"SHOW COLUMNS FROM {table} LIKE %s", (column,))
                if not cur.fetchone():
                    cur.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
            ensure_column("users", "theme", "theme VARCHAR(80) NOT NULL DEFAULT '' AFTER avatar")
            ensure_column("users", "banner", "banner VARCHAR(255) NOT NULL DEFAULT '' AFTER avatar")
            ensure_column("users", "is_ai", "is_ai TINYINT NOT NULL DEFAULT 0 AFTER banner")
            ensure_column("posts", "kind", "kind VARCHAR(20) NOT NULL DEFAULT 'article' AFTER allow_comments")
            ensure_column("posts", "quote_post_id", "quote_post_id INT NULL AFTER kind")
            ensure_column("posts", "is_sensitive", "is_sensitive TINYINT NOT NULL DEFAULT 0 AFTER quote_post_id")
            ensure_column("posts", "media_review_status", "media_review_status VARCHAR(20) NOT NULL DEFAULT '' AFTER review_note")
            ensure_column("posts", "media_review_note", "media_review_note VARCHAR(480) NOT NULL DEFAULT '' AFTER media_review_status")
            ensure_column("posts", "media_reviewed_at", "media_reviewed_at DATETIME NULL AFTER media_review_note")
            ensure_column("users", "realname_status", "realname_status VARCHAR(20) NOT NULL DEFAULT 'none' AFTER status")
            ensure_column("users", "realname_name", "realname_name VARCHAR(60) NOT NULL DEFAULT '' AFTER realname_status")
            ensure_column("ai_authors", "is_sensitive", "is_sensitive TINYINT NOT NULL DEFAULT 0 AFTER auto_publish")
            ensure_column("ai_authors", "video_enabled", "video_enabled TINYINT NOT NULL DEFAULT 1 AFTER is_sensitive")
            ensure_column("ai_authors", "video_every", "video_every INT NOT NULL DEFAULT 3 AFTER video_enabled")
            ensure_column("posts", "media_url", "media_url VARCHAR(255) NOT NULL DEFAULT '' AFTER is_sensitive")
            ensure_column("posts", "media_type", "media_type VARCHAR(20) NOT NULL DEFAULT '' AFTER media_url")
            ensure_column("posts", "poll_json", "poll_json LONGTEXT NULL AFTER media_type")
            ensure_column("posts", "poll_ends_at", "poll_ends_at DATETIME NULL AFTER poll_json")
            ensure_column("posts", "reply_policy", "reply_policy VARCHAR(20) NOT NULL DEFAULT 'everyone' AFTER poll_ends_at")
            ensure_column("posts", "scheduled_at", "scheduled_at DATETIME NULL AFTER reply_policy")
            ensure_column("posts", "edited_at", "edited_at DATETIME NULL AFTER scheduled_at")
            ensure_column("posts", "edit_count", "edit_count INT NOT NULL DEFAULT 0 AFTER edited_at")
            ensure_column("posts", "ai_retry_after", "ai_retry_after DATETIME NULL AFTER edit_count")
            ensure_column("posts", "ai_retry_count", "ai_retry_count INT NOT NULL DEFAULT 0 AFTER ai_retry_after")
            ensure_column("posts", "ai_last_try_at", "ai_last_try_at DATETIME NULL AFTER ai_retry_count")
            ensure_column("conversations", "conv_status", "conv_status VARCHAR(20) NOT NULL DEFAULT 'inbox' AFTER user_b")
            ensure_column("conversations", "request_by", "request_by INT NULL AFTER conv_status")
            ensure_column("conversations", "accepted_at", "accepted_at DATETIME NULL AFTER request_by")
            ensure_column("messages", "media_url", "media_url VARCHAR(255) NOT NULL DEFAULT '' AFTER content")
            ensure_column("messages", "media_type", "media_type VARCHAR(20) NOT NULL DEFAULT '' AFTER media_url")
            ensure_column("messages", "media_name", "media_name VARCHAR(160) NOT NULL DEFAULT '' AFTER media_type")


def query(sql: str, args: tuple | list = ()) -> list[dict[str, Any]]:
    with connect() as c:
        with c.cursor() as cur:
            cur.execute(sql, args)
            return list(cur.fetchall())


def one(sql: str, args: tuple | list = ()) -> dict[str, Any] | None:
    with connect() as c:
        with c.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()


def scalar(sql: str, args: tuple | list = (), default: Any = 0) -> Any:
    row = one(sql, args)
    if not row:
        return default
    val = next(iter(row.values()), default)
    return default if val is None else val


def execute(sql: str, args: tuple | list = ()) -> int:
    with connect() as c:
        with c.cursor() as cur:
            cur.execute(sql, args)
            return cur.lastrowid or cur.rowcount


def executemany(sql: str, seq: list[tuple]) -> int:
    if not seq:
        return 0
    with connect() as c:
        with c.cursor() as cur:
            return cur.executemany(sql, seq)


def settings(force: bool = False) -> dict[str, str]:
    global _settings_cache, _settings_cache_at
    if force or not _settings_cache or time.time() - _settings_cache_at > 15:
        rows = query("SELECT k, v FROM settings")
        _settings_cache = {r["k"]: r["v"] for r in rows}
        _settings_cache_at = time.time()
    return dict(_settings_cache)


def setting(key: str, default: str = "") -> str:
    return settings().get(key, default)


def save_setting(key: str, value: str) -> None:
    execute(
        "INSERT INTO settings (k, v) VALUES (%s, %s) ON DUPLICATE KEY UPDATE v = VALUES(v)",
        (key, str(value)),
    )
    settings(force=True)


DEFAULT_SETTINGS = {
    "site_name": "琮盉",
    "site_tagline": "记录、分享，和一群有意思的人聊聊天。",
    "site_description": "琮盉是一个轻量开放的多用户社区与博客，支持发帖、长文、私信、AI 作家和今日热点。",
    "site_keywords": "琮盉,社区,博客,动态,AI作家,今日热点",
    "allow_register": "1",
    "allow_comment": "1",
    "comment_need_review": "0",
    "human_verify_enabled": "1",
    "posts_per_page": "9",
    "active_theme": "clean",
    "footer_text": "琮盉 CONGHE · 自托管社区",
}


def ensure_default_settings() -> None:
    for k, v in DEFAULT_SETTINGS.items():
        execute("INSERT IGNORE INTO settings (k, v) VALUES (%s, %s)", (k, v))
    settings(force=True)