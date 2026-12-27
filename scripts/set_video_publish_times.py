#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把已生成的 AI 短视频发布时间改成虚构时间：每位作家最新一条为当前时间，其余错开在过去。"""
import sys
from datetime import datetime, timedelta

sys.path.insert(0, '/vol1/1000/conghe/server')
import db

# 每位作家 5 条旧视频相对当前时间的虚构偏移（由新到旧）
OLD_OFFSETS = [
    timedelta(hours=19, minutes=12),
    timedelta(days=2, hours=5, minutes=26),
    timedelta(days=4, hours=2, minutes=8),
    timedelta(days=7, hours=6, minutes=41),
    timedelta(days=11, hours=4, minutes=17),
]
AUTHOR_EXTRA_MIN = {"ai_ache": 0, "ai_xiaoman": 23, "ai_laoqin": 47, "ai_qixi": 71}

now = datetime.now().replace(microsecond=0)
rows = db.query(
    """SELECT p.id, p.title, p.user_id, u.username, u.display_name
       FROM posts p JOIN users u ON u.id=p.user_id
       WHERE p.media_type='video' AND p.status='published'
       ORDER BY u.username, p.id DESC"""
)
by_user: dict[str, list[dict]] = {}
for r in rows:
    by_user.setdefault(r["username"], []).append(r)
print("NOW", now)
for username, items in sorted(by_user.items()):
    extra = AUTHOR_EXTRA_MIN.get(username, 0)
    for idx, r in enumerate(items):
        if idx == 0:
            t = now  # 最新一条 = 现在时间
        else:
            off = OLD_OFFSETS[min(idx - 1, len(OLD_OFFSETS) - 1)] + timedelta(minutes=extra)
            t = now - off
        db.execute(
            "UPDATE posts SET published_at=%s, created_at=%s, updated_at=%s WHERE id=%s",
            (t, t, t, int(r["id"])),
        )
        print(f"{username}\t{t.strftime('%Y-%m-%d %H:%M:%S')}\t{idx}\t{r['title']}")
print("UPDATED", len(rows))