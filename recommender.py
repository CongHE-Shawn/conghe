#!/usr/bin/env python3
"""琮盉个性化帖子推荐算法 v3（多路召回 + 特征融合 + 多样性重排）。

推荐管线（四阶段）：
1. 候选召回：最近已发布帖子（含置顶），结合拉黑/静音/屏蔽词过滤。
2. 用户兴趣建模：
   - 显式反馈：点赞 / 收藏 / 转发 / 评论，按行为权重与时间衰减聚合；
   - 内容画像：标签、分区、标题/摘要的字符二元组语义向量（长短期双窗口）；
   - 社交画像：关注、二度人脉（好友的关注）、作者互动偏好；
   - 协同过滤：基于共同互动行为的 user-based CF，找到相似用户并统计其偏好的候选；
   - 曝光抑制：记录 feed_impressions，降低近期已展示帖子权重。
3. 排序打分：内容相似 + 社交关系 + 协同信号 + 互动质量（贝叶斯平滑）+ 时效性
   + 冷启动扶持 + 探索噪声 + 负反馈（已互动降权、作者负面状态）。
4. 多样性重排（MMR 变体）：对同作者、同分区、同标签重复进行动态惩罚，
   限制单一作者/单一 AI 作家刷屏，保证信息流新鲜感和覆盖率。
未登录用户走“热度 + 时效 + 多样性 + 探索”的通用排序。
"""
from __future__ import annotations

import hashlib
import math
import re
import time
from datetime import datetime

import db
import social_extra

ALGO_VERSION = "conghe-feed-v3.0"

# ------------------------------ 可调权重 ------------------------------
W_CONTENT = 1.55          # 内容画像（标签/分区/标题语义）
W_SOCIAL = 1.15           # 关注/作者亲和
W_CF = 0.95               # 协同过滤
W_QUALITY = 0.85          # 互动质量
W_FRESH = 1.20            # 时效衰减
W_PINNED = 10.0           # 置顶
W_FOLLOW_BOOST = 0.55     # 直接关注作者
W_FOF = 0.18              # 二度人脉
W_COLD_START = 0.32       # 新帖冷启动曝光扶持
W_EXPLORE = 0.10          # 探索随机扰动
W_IMPRESSION_PENALTY = 0.30
W_AI_PENALTY = 0.92

HALF_LIFE_RECENT_H = 48.0     # 新鲜度半衰期
HALF_LIFE_IMPRESSION_D = 3.0  # 曝光抑制半衰期
PROFILE_TTL = 120.0
MAX_CANDIDATES = 320
PROFILE_CACHE: dict[int, tuple[float, dict]] = {}

STOPWORDS = {
    "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一", "一个", "上", "也", "很", "到", "说",
    "要", "去", "你", "会", "着", "没有", "看", "好", "自己", "这", "那", "今天", "一下", "什么", "怎么", "真的",
    "可以", "就是", "还是", "但是", "因为", "所以", "感觉", "觉得", "然后", "现在", "已经", "这个", "那个",
    "the", "and", "for", "with", "that", "this", "you", "are", "was", "have", "to", "of", "in", "is", "it",
}

ACTION_WEIGHTS = {
    "like": 1.0,
    "bookmark": 1.55,
    "repost": 1.75,
    "comment": 1.25,
}


def _as_dt(v) -> datetime | None:
    if isinstance(v, datetime):
        return v
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v)[:19].replace("T", " "))
    except Exception:
        return None


def _hours_since(v, now: datetime) -> float:
    d = _as_dt(v)
    if not d:
        return 24.0 * 30
    return max(0.0, (now - d).total_seconds() / 3600.0)


def _norm(values: dict, cap: float = 1.0) -> dict:
    if not values:
        return {}
    m = max(values.values()) or 1.0
    return {k: (v / m) * cap for k, v in values.items() if v > 0}


def _tokens(text: str) -> set[str]:
    """轻量中文/英文分词：中文连续串取二元组，英文数字取长度>=2的词。"""
    out: set[str] = set()
    if not text:
        return out
    low = str(text).lower()
    for w in re.findall(r"[a-z0-9_]{2,}", low):
        if w not in STOPWORDS:
            out.add(w)
    for run in re.findall(r"[\u4e00-\u9fff]+", low):
        if len(run) == 1:
            if run not in STOPWORDS:
                out.add(run)
            continue
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg not in STOPWORDS:
                out.add(bg)
    return out


def _post_text(p: dict) -> str:
    return f"{p.get('title') or ''} {p.get('excerpt') or ''} {p.get('category_name') or ''}"


def _load_tags(post_ids: list[int]) -> dict[int, set[int]]:
    if not post_ids:
        return {}
    out: dict[int, set[int]] = {pid: set() for pid in post_ids}
    ph = ",".join(["%s"] * len(post_ids))
    try:
        rows = db.query(f"SELECT pt.post_id, pt.tag_id FROM post_tags pt WHERE pt.post_id IN ({ph})", tuple(post_ids))
        for r in rows:
            out.setdefault(int(r["post_id"]), set()).add(int(r["tag_id"]))
    except Exception:
        pass
    return out


def _load_post_meta(post_ids: list[int]) -> dict[int, dict]:
    if not post_ids:
        return {}
    ph = ",".join(["%s"] * len(post_ids))
    rows = db.query(
        f"SELECT p.id, p.user_id, p.category_id, p.title, p.excerpt, c.name AS category_name "
        f"FROM posts p LEFT JOIN categories c ON c.id=p.category_id WHERE p.id IN ({ph})",
        tuple(post_ids),
    )
    tags = _load_tags(post_ids)
    out = {}
    for r in rows:
        pid = int(r["id"])
        out[pid] = {
            "post_id": pid,
            "user_id": int(r.get("user_id") or 0),
            "category_id": int(r["category_id"]) if r.get("category_id") is not None else 0,
            "title": r.get("title") or "",
            "excerpt": r.get("excerpt") or "",
            "category_name": r.get("category_name") or "",
            "tags": tags.get(pid, set()),
        }
    return out


def _build_profile(uid: int, now: datetime) -> dict:
    """构建登录用户的兴趣画像（带 TTL 缓存）。"""
    cached = PROFILE_CACHE.get(uid)
    if cached and time.time() - cached[0] < PROFILE_TTL:
        return cached[1]
    profile = {
        "authors": {}, "categories": {}, "tags": {}, "tokens": {},
        "following": set(), "fof": {}, "cf": {},
        "interacted": {}, "impressions": {}, "ai_pref": 0.0, "history_count": 0,
    }
    if not uid:
        return profile
    try:
        # 1) 用户互动行为（显式反馈）
        rows = db.query(
            "(SELECT 'like' AS t, post_id, created_at FROM likes WHERE user_id=%s) "
            "UNION ALL (SELECT 'bookmark' AS t, post_id, created_at FROM bookmarks WHERE user_id=%s) "
            "UNION ALL (SELECT 'repost' AS t, post_id, created_at FROM reposts WHERE user_id=%s) "
            "UNION ALL (SELECT 'comment' AS t, post_id, created_at FROM comments WHERE user_id=%s AND status='approved') "
            "ORDER BY created_at DESC LIMIT 500",
            (uid, uid, uid, uid),
        )
        action_by_post: dict[int, list[tuple[str, datetime | None]]] = {}
        for r in rows:
            pid = int(r["post_id"])
            action_by_post.setdefault(pid, []).append((str(r["t"]), _as_dt(r["created_at"])))
        history_ids = list(action_by_post.keys())[:220]
        meta = _load_post_meta(history_ids)
        # 2) 内容画像（短期 7 天放大 + 长期 45 天衰减）
        author_scores: dict[int, float] = {}
        cat_scores: dict[int, float] = {}
        tag_scores: dict[int, float] = {}
        token_scores: dict[str, float] = {}
        interacted: dict[int, float] = {}
        for pid in history_ids:
            m = meta.get(pid)
            if not m:
                continue
            acts = action_by_post.get(pid, [])
            w = 0.0
            for t, ts in acts:
                age_h = 24 * 30 if not ts else max(0.0, (now - ts).total_seconds() / 3600.0)
                decay_long = 0.5 ** (age_h / (24 * 45))
                recent_boost = 1.6 if age_h <= 24 * 7 else 1.0
                w += ACTION_WEIGHTS.get(t, 1.0) * (0.35 + 0.65 * decay_long) * recent_boost
            if w <= 0:
                continue
            interacted[pid] = min(w, 6.0)
            aid = m["user_id"]
            if aid and aid != uid:
                author_scores[aid] = author_scores.get(aid, 0.0) + w
            if m["category_id"]:
                cat_scores[m["category_id"]] = cat_scores.get(m["category_id"], 0.0) + w
            for tid in m["tags"]:
                tag_scores[tid] = tag_scores.get(tid, 0.0) + w
            for tok in _tokens(_post_text(m)):
                token_scores[tok] = token_scores.get(tok, 0.0) + w
        profile["history_count"] = len(interacted)
        profile["interacted"] = interacted
        profile["authors"] = _norm(author_scores)
        profile["categories"] = _norm(cat_scores)
        profile["tags"] = _norm(tag_scores)
        # 控制语义向量规模，保留权重最高的 240 个 token
        top_tokens = sorted(token_scores.items(), key=lambda x: x[1], reverse=True)[:240]
        profile["tokens"] = _norm(dict(top_tokens))

        # 3) 社交画像：直接关注 + 二度人脉
        f_rows = db.query("SELECT following_id FROM follows WHERE follower_id=%s", (uid,))
        following = {int(r["following_id"]) for r in f_rows}
        profile["following"] = following
        if following:
            ph = ",".join(["%s"] * len(following))
            fof_rows = db.query(f"SELECT following_id, COUNT(*) AS c FROM follows WHERE follower_id IN ({ph}) GROUP BY following_id", tuple(following))
            fof = {}
            for r in fof_rows:
                fid = int(r["following_id"])
                if fid != uid and fid not in following:
                    fof[fid] = min(1.0, math.log1p(int(r.get("c") or 0)) / 2.0)
            profile["fof"] = _norm(fof)

        # 4) 协同过滤（User-CF）：找到与当前用户共同互动过的相似用户
        cf = {}
        if history_ids:
            ph = ",".join(["%s"] * len(history_ids))
            src_rows = db.query(
                "(SELECT user_id, post_id FROM likes WHERE post_id IN (%s)) UNION ALL "
                "(SELECT user_id, post_id FROM bookmarks WHERE post_id IN (%s)) UNION ALL "
                "(SELECT user_id, post_id FROM reposts WHERE post_id IN (%s))" % ((ph,) * 3),
                tuple(history_ids) * 3,
            )
            neighbor_overlap: dict[int, float] = {}
            user_items: dict[int, set[int]] = {}
            for r in src_rows:
                ouid = int(r["user_id"])
                if ouid == uid:
                    continue
                pid = int(r["post_id"])
                iw = interacted.get(pid, 1.0)
                neighbor_overlap[ouid] = neighbor_overlap.get(ouid, 0.0) + iw
                user_items.setdefault(ouid, set()).add(pid)
            top_neighbors = sorted(neighbor_overlap.items(), key=lambda x: x[1], reverse=True)[:60]
            if top_neighbors:
                # 候选池内其它用户的行为：等候选加载后计算；先保存相似用户权重
                total_own = sum(interacted.values()) or 1.0
                cf = {ouid: score / math.sqrt(max(1, len(user_items.get(ouid, ()))) * total_own)
                      for ouid, score in top_neighbors}
                profile["cf"] = _norm(cf)

        # 5) 曝光历史（仅统计 20 分钟之前的展示，避免翻页时排序抖动）
        imp_rows = db.query(
            "SELECT post_id, shown_count, last_shown_at FROM feed_impressions "
            "WHERE user_id=%s AND last_shown_at < DATE_SUB(NOW(), INTERVAL 20 MINUTE) ORDER BY last_shown_at DESC LIMIT 300",
            (uid,),
        )
        imps = {}
        for r in imp_rows:
            days = max(0.0, _hours_since(r.get("last_shown_at"), now) / 24.0)
            decay = 0.5 ** (days / HALF_LIFE_IMPRESSION_D)
            imps[int(r["post_id"])] = min(1.5, decay * (0.55 + 0.25 * min(3, int(r.get("shown_count") or 1))))
        profile["impressions"] = imps
    except Exception:
        # 推荐系统降级：保留已构建的部分画像
        pass
    PROFILE_CACHE[uid] = (time.time(), profile)
    return profile


def _cf_scores(uid: int, profile: dict, cand_ids: list[int]) -> dict[int, float]:
    """统计相似用户对候选帖子产生的协同得分。"""
    cf = profile.get("cf") or {}
    if not cf or not cand_ids:
        return {}
    ph = ",".join(["%s"] * len(cand_ids))
    try:
        rows = db.query(
            "(SELECT user_id, post_id FROM likes WHERE post_id IN (%s)) UNION ALL "
            "(SELECT user_id, post_id FROM bookmarks WHERE post_id IN (%s)) UNION ALL "
            "(SELECT user_id, post_id FROM reposts WHERE post_id IN (%s))" % ((ph,) * 3),
            tuple(cand_ids) * 3,
        )
    except Exception:
        return {}
    out: dict[int, float] = {}
    for r in rows:
        ouid = int(r["user_id"])
        w = cf.get(ouid)
        if not w:
            continue
        pid = int(r["post_id"])
        out[pid] = out.get(pid, 0.0) + w
    return out


def _quality(post: dict, bookmark_counts: dict[int, int]) -> float:
    likes = int(post.get("likes_count") or 0)
    comments = int(post.get("comments_count") or 0)
    reposts = int(post.get("reposts_count") or 0)
    bms = int(bookmark_counts.get(int(post.get("id")), 0))
    views = int(post.get("views") or 0)
    weighted = likes * 1.0 + comments * 2.1 + reposts * 2.4 + bms * 2.8 + min(views, 5000) * 0.02
    # 贝叶斯平滑互动率（先验 3 次互动 / 20 曝光）+ 对数热度
    rate = (weighted + 0.45) / (views + 20.0)
    log_hot = math.log1p(weighted)
    return min(2.4, 0.55 * min(1.4, rate * 9.0) + 0.55 * min(1.4, log_hot / 3.2))


def _explore_noise(uid: int, pid: int) -> float:
    """确定性伪随机探索分（同一用户同一天稳定，跨天探索新内容）。"""
    day = time.strftime("%Y-%m-%d")
    h = hashlib.sha1(f"{uid}:{pid}:{day}".encode()).digest()
    return (int.from_bytes(h[:4], "big") / 0xFFFFFFFF) * 2.0 - 1.0


def recommend(uid: int, page: int, per: int, post_select: str, record: bool = True) -> tuple[list[dict], bool, dict]:
    """返回 (当前页帖子列表, 是否还有下一页, 调试元数据)。"""
    now = datetime.now()
    per = max(1, min(50, int(per)))
    page = max(1, int(page))
    base_params = (uid, uid, uid)
    rows = db.query(
        post_select + "WHERE p.status='published' "
        "ORDER BY p.is_pinned DESC, COALESCE(p.published_at, p.created_at) DESC, p.id DESC LIMIT %s",
        (*base_params, MAX_CANDIDATES + 40),
    )
    # 拉黑/静音/屏蔽词过滤
    if uid and rows:
        rows = social_extra.filter_posts(rows, uid)
    if not rows:
        return [], False, {"algorithm": ALGO_VERSION, "candidates": 0}

    viewed_pinned = viewed_pinned_ids(uid) if uid else set()
    profile = _build_profile(uid, now) if uid else {
        "authors": {}, "categories": {}, "tags": {}, "tokens": {}, "following": set(), "fof": {},
        "cf": {}, "interacted": {}, "impressions": {}, "history_count": 0,
    }
    cand_ids = [int(p["id"]) for p in rows]
    tags_by_post = _load_tags(cand_ids)
    # 收藏数（POST_SELECT 中未包含）
    bm_counts: dict[int, int] = {}
    try:
        ph = ",".join(["%s"] * len(cand_ids))
        for r in db.query(f"SELECT post_id, COUNT(*) AS c FROM bookmarks WHERE post_id IN ({ph}) GROUP BY post_id", tuple(cand_ids)):
            bm_counts[int(r["post_id"])] = int(r.get("c") or 0)
    except Exception:
        pass
    cf_raw = _cf_scores(uid, profile, cand_ids) if uid and profile.get("cf") else {}
    cf_max = max(cf_raw.values()) if cf_raw else 1.0
    following = profile.get("following") or set()
    pf_authors = profile.get("authors") or {}
    pf_cats = profile.get("categories") or {}
    pf_tags = profile.get("tags") or {}
    pf_tokens = profile.get("tokens") or {}
    pf_fof = profile.get("fof") or {}
    interacted = profile.get("interacted") or {}
    impressions = profile.get("impressions") or {}
    has_history = bool(pf_authors or pf_cats or pf_tags or pf_tokens)

    scored: dict[int, float] = {}
    reasons: dict[int, dict] = {}
    by_id = {int(p["id"]): p for p in rows}
    for p in rows:
        pid = int(p["id"])
        aid = int(p.get("user_id") or 0)
        cat_id = int(p["category_id"]) if p.get("category_id") is not None else 0
        tags = tags_by_post.get(pid, set())
        age_h = _hours_since(p.get("published_at") or p.get("created_at"), now)
        fresh = 0.5 ** (age_h / HALF_LIFE_RECENT_H)

        # ---- 内容画像分：标签 0.40 + 分区 0.20 + 标题语义 0.40
        content = 0.0
        if has_history:
            tag_part = sum(pf_tags.get(t, 0.0) for t in tags) / max(1, len(tags)) if tags else 0.0
            cat_part = pf_cats.get(cat_id, 0.0)
            toks = _tokens(_post_text(p))
            tok_part = (sum(pf_tokens.get(t, 0.0) for t in toks) / math.sqrt(max(1, len(toks)))) if toks else 0.0
            content = min(1.6, 0.40 * tag_part + 0.20 * cat_part + 0.40 * tok_part)

        # ---- 社交分：关注 1.0；作者亲和 0.8；二度人脉 0.25
        social = 0.0
        if uid:
            if aid in following:
                social += W_FOLLOW_BOOST
            if aid in pf_authors:
                social += 0.8 * pf_authors[aid]
            if aid in pf_fof:
                social += W_FOF * pf_fof[aid]

        # ---- 协同分
        cf_score = 0.95 * (cf_raw.get(pid, 0.0) / cf_max) if cf_raw else 0.0

        # ---- 质量分 + 时效 + 冷启动
        quality = _quality(p, bm_counts)
        fresh_score = W_FRESH * fresh
        cold = 0.0
        if age_h <= 6.0 and int(p.get("views") or 0) < 30:
            cold = W_COLD_START * (1.0 - age_h / 6.0) * (0.5 + 0.5 * _explore_noise(uid or 0, pid))
        pinned = W_PINNED if (int(p.get("is_pinned") or 0) and pid not in viewed_pinned) else 0.0
        if pid in viewed_pinned:
            # 用户已经查看过这条全站置顶帖：不再在其信息流中置顶，也不再显示置顶标记
            p["is_pinned"] = 0

        # ---- 负反馈 / 曝光抑制 / AI 刷屏抑制
        penalty = 0.0
        if pid in interacted:
            penalty += 0.55 * min(1.0, interacted[pid] / 3.0)
        if pid in impressions:
            penalty += W_IMPRESSION_PENALTY * impressions[pid]
        if aid == uid:
            penalty += 0.30
        ai_factor = W_AI_PENALTY if int(p.get("author_is_ai") or 0) else 1.0
        # 媒体/投票内容轻微加权（社区消费偏好）
        media_bonus = 0.05 if (p.get("media_url") or p.get("poll_json")) else 0.0
        explore = (W_EXPLORE if uid else 0.22) * _explore_noise(uid or 0, pid)

        score = (
            W_CONTENT * content + social + W_CF * cf_score + W_QUALITY * quality
            + fresh_score + cold + pinned + media_bonus + explore - penalty
        ) * ai_factor
        scored[pid] = score
        reasons[pid] = {
            "content": round(content, 3), "social": round(social, 3), "cf": round(cf_score, 3),
            "quality": round(quality, 3), "fresh": round(fresh_score, 3), "cold": round(cold, 3),
            "penalty": round(penalty, 3), "score": round(score, 3),
        }

    # ---------------- 多样性重排（MMR 变体） ----------------
    remaining = set(scored.keys())
    ordered: list[int] = []
    author_seen: dict[int, int] = {}
    cat_seen: dict[int, int] = {}
    tag_seen: dict[int, int] = {}
    ai_recent = 0
    total_n = len(remaining)
    pos = 0
    while remaining and len(ordered) < min(total_n, page * per + 100):
        best_pid = None
        best_val = None
        for pid in remaining:
            p = by_id[pid]
            aid = int(p.get("user_id") or 0)
            cat = int(p["category_id"]) if p.get("category_id") is not None else 0
            tags = tags_by_post.get(pid, set())
            penalty = 0.0
            if author_seen.get(aid, 0):
                penalty += 0.46 * author_seen[aid] ** 1.15
            if cat and cat_seen.get(cat, 0):
                penalty += 0.11 * cat_seen[cat]
            if tags:
                overlap = sum(tag_seen.get(t, 0) for t in tags) / len(tags)
                penalty += 0.07 * overlap
            is_ai = int(p.get("author_is_ai") or 0)
            if is_ai and ai_recent >= 3:
                penalty += 0.12 * (ai_recent - 2)
            val = scored[pid] - penalty
            if best_val is None or val > best_val:
                best_val = val
                best_pid = pid
        if best_pid is None:
            break
        remaining.remove(best_pid)
        p = by_id[best_pid]
        ordered.append(best_pid)
        aid = int(p.get("user_id") or 0)
        cat = int(p["category_id"]) if p.get("category_id") is not None else 0
        author_seen[aid] = author_seen.get(aid, 0) + 1
        if cat:
            cat_seen[cat] = cat_seen.get(cat, 0) + 1
        for t in tags_by_post.get(best_pid, set()):
            tag_seen[t] = tag_seen.get(t, 0) + 1
        if int(p.get("author_is_ai") or 0):
            ai_recent += 1
        else:
            ai_recent = max(0, ai_recent - 1)
        pos += 1

    start = (page - 1) * per
    page_ids = ordered[start:start + per]
    posts = [by_id[pid] for pid in page_ids]
    has_more = len(ordered) > start + per or len(remaining) > 0

    # 记录曝光（用于后续抑制；仅登录用户）
    if uid and record and page_ids:
        try:
            db.executemany(
                "INSERT INTO feed_impressions (user_id, post_id, shown_count, last_shown_at) VALUES (%s,%s,1,NOW()) "
                "ON DUPLICATE KEY UPDATE shown_count=shown_count+1, last_shown_at=NOW()",
                [(uid, pid) for pid in page_ids],
            )
            # 清掉当前用户缓存，让下次打开首页能看到曝光更新
            PROFILE_CACHE.pop(uid, None)
        except Exception:
            pass

    meta = {
        "algorithm": ALGO_VERSION,
        "candidates": len(rows),
        "ranked": len(ordered),
        "history": profile.get("history_count", 0),
        "viewed_pinned": len(viewed_pinned),
        "page": page,
        "has_history": has_history,
        "top_reasons": [{"post_id": pid, **reasons.get(pid, {})} for pid in page_ids[:3]],
    }
    return posts, has_more, meta


def viewed_pinned_ids(uid: int) -> set[int]:
    """返回该用户已经查看过、不再需要置顶的全站置顶帖 id 集合。"""
    if not uid:
        return set()
    try:
        rows = db.query("SELECT post_id FROM pinned_views WHERE user_id=%s", (int(uid),))
        return {int(r["post_id"]) for r in rows}
    except Exception:
        return set()


def mark_pinned_viewed(uid: int, post_id: int) -> None:
    """用户打开某条全站置顶帖后记录一次，之后该帖只在该用户信息流里取消置顶。"""
    if not uid or not post_id:
        return
    try:
        db.execute(
            "INSERT IGNORE INTO pinned_views (user_id, post_id) SELECT %s, id FROM posts WHERE id=%s AND is_pinned=1",
            (int(uid), int(post_id)),
        )
        PROFILE_CACHE.pop(int(uid), None)
    except Exception:
        pass


def invalidate(uid: int = 0) -> None:
    if uid:
        PROFILE_CACHE.pop(int(uid), None)
    else:
        PROFILE_CACHE.clear()
