"""Project sampled follower history and stored Xiaohongshu discussions into dashboard metrics."""

import re
import time
from collections import Counter
from datetime import datetime, timedelta

from comment_analysis import classify_comments, compile_topics
from input_values import compact_count


def comment_growth(points, now):
    """Compare distinct observations from one feed, at most a day apart."""
    if len(points) < 2:
        return None
    end, total = points[-1]
    if now - end > 86400:
        return None
    for ts, value in points[:-1]:
        if 0 < end - ts <= 86400:
            return {"span": end - ts, "d": total - value}
    return None


def follower_daily(rows):
    """按天算新增：当天最后一个数 − 前一天最后一个数。第一天只能从开始记的那一刻算起。"""
    days = {}
    for ts, c in rows:
        d = time.strftime("%Y-%m-%d", time.localtime(ts))
        if d in days:
            days[d][1] = c
        else:
            days[d] = [c, c, ts]
    out, prev, prev_day = [], None, None
    for d in sorted(days):
        first, last, ts0 = days[d]
        gap = 0
        if prev_day:
            t1, t0 = time.strptime(d, "%Y-%m-%d"), time.strptime(prev_day, "%Y-%m-%d")
            gap = max(0, round((time.mktime(t1) - time.mktime(t0)) / 86400) - 1)
        out.append({"day": d, "delta": last - (first if prev is None else prev), "end": last,
                    "from_start": prev is None, "start_ts": ts0 if prev is None else None, "gap_days": gap})
        prev, prev_day = last, d
    return out[-90:]


def xhs_time(raw, observed):
    """Resolve relative dates against the observation that supplied them."""
    value = str(raw or "").strip()
    base = datetime.fromtimestamp(observed or time.time())
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%m-%d"):
        try:
            dt = datetime.strptime(value, fmt) if fmt != "%m-%d" else datetime.strptime(f"{base.year}-{value}", "%Y-%m-%d")
            if fmt == "%m-%d" and dt.date() > base.date():
                dt = dt.replace(year=base.year-1)
            return int(dt.timestamp())
        except ValueError:
            pass
    if value.startswith(("今天", "昨天", "前天")):
        day = base - timedelta(days={"今天":0, "昨天":1, "前天":2}[value[:2]])
        return int(day.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    delay = re.match(r"^(\d+)\s*(分钟|小时|天)前", value)
    if delay:
        return int(base.timestamp()) - int(delay[1]) * {"分钟":60, "小时":3600, "天":86400}[delay[2]]
    return int(base.timestamp()) if value == "刚刚" else 0


def xhs_audience(archive, snapshots, topics, follow=None, seen=None):
    works, groups, own = [], {}, []
    people, visits = {}, Counter()
    patterns = compile_topics(topics)
    for w in archive.get("items", []):
        snap = snapshots[w["id"]]
        if w.get("scheduled") or not snap.get("synced_at"):
            continue
        iid = w["id"]
        works.append({"item_id": iid, "label": w.get("label") or w["title"], "source_title": w["title"]})
        rows = snap["rows"]
        replied = {}
        for pos, r in enumerate(rows):
            if not r["is_me"] or not r.get("parent"):
                continue
            mention = re.match(r"^回复\s*(.+?)\s*[:：]", r["text"])
            if mention:
                targets = [prev for prev in rows[:pos] if prev["nick"] == mention[1].strip()
                           and (prev["cid"] == r["parent"] or prev["parent"] == r["parent"])]
                if len(targets) == 1:
                    replied[targets[0]["cid"]] = r["text"]
            else:
                replied[r["parent"]] = r["text"]
        items = []
        for r in rows:
            if r.get("automated"):
                continue
            if r["is_me"]:
                own.append(r["text"])
            elif r.get("uid"):
                people.setdefault(r["uid"], set()).add(iid)
                visits[r["uid"]] += 1
            items.append({**r, "ctime": xhs_time(r.get("date"), snap["synced_at"]), "avatar": "", "item_id": iid, "first_seen": r.get("first_seen", 0)})
        # The web page gives a day, so minute-level burst detection is unavailable.
        classified = classify_comments(items, (seen or {}).get(iid, 0), replied, follow or {}, patterns, detect_bursts=False)
        for c, original in zip(classified, items):
            c["date_label"] = original.get("date") or ""
            c["parent"] = original.get("parent") or ""
            c["_who"] = c["_uid"]
        groups[iid] = classified
    for items in groups.values():
        for c in items:
            n = len(people.get(c["_who"], set()))
            c["fan"] = {"works": n, "n": visits[c["_who"]]} if n >= 2 else None
    return works, groups, own[:20]


def xhs_count_pending(note, snapshot):
    return compact_count(note.get("comments")) == 0 and bool(snapshot.get("rows"))


def xhs_coverage(archive, snapshots):
    notes = [w for w in archive.get("items", []) if not w.get("scheduled")]
    dates = [snapshots[n["id"]].get("synced_at") for n in notes]
    observed = [t for t in dates if t]
    now = int(time.time())
    return {"published": len(notes), "scheduled": len(archive.get("items", [])) - len(notes),
            "pending_zero": sum(xhs_count_pending(n, snapshots[n["id"]]) for n in notes),
            "sampled": len(observed), "stale": sum(now - t >= 86400 for t in observed),
            "latest": max(observed, default=None), "earliest": min(observed, default=None)}


def xhs_board(archive, snapshots, topics_config, follow, seen):
    account = archive.get("account") or {}
    _, groups, _ = xhs_audience(archive, snapshots, topics_config, follow, seen)
    works, stream, topics, followups = [], [], Counter(), []
    for note in archive.get("items", []):
        iid = note["id"]
        snap = snapshots[iid]
        discovered = {r["cid"]: r.get("first_seen") or 0 for r in snap.get("rows", [])}
        new_ids = {cid for cid, ts in discovered.items() if ts > seen.get(iid, 0)}
        rows = [c for c in groups.get(iid, []) if not c["is_me"] and not c["emoji_only"] and not c["batchy"]]
        for row in rows:
            item = {"cid": row["cid"], "item": iid, "nick": row["nick"], "text": row["text"], "ctime": row["ctime"],
                    "first_seen": discovered.get(row["cid"], 0), "new": row["cid"] in new_ids, "q": bool(row["is_q"]), "open": bool(row["is_q"] and not row["my_reply"])}
            stream.append(item)
            topics.update(row["topics"])
            if follow.get(row["cid"]) == iid:
                followups.append(item)
        pending = xhs_count_pending(note, snap)
        works.append({"item_id": iid, "label": note.get("label") or note["title"], "source_title": note["title"], "auto": not note.get("scheduled"),
                      "published": xhs_time(note.get("date"), archive.get("synced_at")), "scheduled": note.get("scheduled"),
                      "url": note.get("url"), "totals": note.get("comment_history", []),
                      "metrics": {k:compact_count(note.get(raw)) for k,raw in (("play_count","views"),("digg_count","likes"),("collect_count","collects"),("share_count","shares"))},
                      "pending_zero": pending, "total": None if pending else compact_count(note.get("comments")),
                      "polled": snap.get("synced_at"), "stored": len(rows),
                      "new": sum(c["cid"] in new_ids for c in rows), "unanswered": sum(bool(c["is_q"] and not c["my_reply"]) for c in rows)})
    stream.sort(key=lambda c: (c["ctime"], c["first_seen"]), reverse=True)
    series = archive.get("follower_history") or []
    ts = archive.get("synced_at")
    daily = follower_daily(series)
    if daily and daily[-1]["gap_days"]:
        # A multi-day interval cannot be labelled as today's change.
        daily_today = None
    else:
        daily_today = daily[-1]["delta"] if daily and daily[-1]["day"] == time.strftime("%Y-%m-%d") else None
    return {"platform": "xiaohongshu", "coverage": xhs_coverage(archive, snapshots), "me": {"nickname": account.get("name") or "小红书", "works": len(works), "likes": compact_count(account.get("likes"))},
            "followers": {"current": account.get("followers"), "series": series, "daily": daily, "since": series[0][0] if series else None,
                          "today": daily_today},
            "now": int(time.time()), "works": works, "stream": stream[:40], "questions": [c for c in stream if c["open"]], "new_comments": [c for c in stream if c["new"]],
            "followups": followups, "stored": len(stream), "insights": {"total": len(stream),
            "topics": [{"name": name, "n": count} for name, count in topics.most_common(6)]},
            "poll": {"last_any": ts, "tasks": {"followers": {"name": "笔记目录与粉丝", "last": ts, "every": 300}}}}
