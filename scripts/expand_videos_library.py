#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扩充站内 AI 短视频库：每位作家补齐到 TARGET 条（默认 6 条）。"""
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, '/vol1/1000/conghe/server')
import db
import ai_writer

TARGET = 6


def fill_author(aid: int, name: str) -> list[str]:
    done = []
    for attempt in range(TARGET * 2):
        cnt = int(db.scalar("SELECT COUNT(*) FROM posts WHERE user_id=(SELECT user_id FROM ai_authors WHERE id=%s) AND media_type='video' AND status='published'", (aid,)) or 0)
        if cnt >= TARGET:
            break
        try:
            res = ai_writer.generate_video_for_author(aid, "")
            done.append(res['title'])
            print(f"[OK] {name} #{cnt + 1}: {res['title']} status={res['status']} dur={res.get('duration')} bytes={res.get('video_bytes')}", flush=True)
        except Exception as exc:
            print(f"[ERR] {name} attempt={attempt}: {exc}", flush=True)
            traceback.print_exc()
            time.sleep(2)
    return done


def main() -> None:
    authors = db.query("SELECT id, name, user_id FROM ai_authors ORDER BY id")
    print("START", [(a['id'], a['name']) for a in authors], flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(fill_author, int(a['id']), a['name']): a['name'] for a in authors}
        for fut in as_completed(futures):
            try:
                done = fut.result()
                print(f"[DONE] {futures[fut]} +{len(done)}", flush=True)
            except Exception as exc:
                print(f"[FAIL] {futures[fut]} {exc}", flush=True)
    rows = db.query("SELECT u.username, COUNT(*) AS n FROM posts p JOIN users u ON u.id=p.user_id WHERE p.media_type='video' AND p.status='published' GROUP BY u.username ORDER BY u.username")
    print("RESULT", {r['username']: int(r['n']) for r in rows}, flush=True)
    print("ALL_DONE", flush=True)


if __name__ == "__main__":
    main()