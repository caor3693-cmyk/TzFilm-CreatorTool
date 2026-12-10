"""Project sampled follower history and stored Xiaohongshu discussions into dashboard metrics."""

import re
import time
from collections import Counter

from comment_analysis import classify_comments, compile_topics
from input_values import compact_count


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


def xhs_audience(archive, snapshots, topics):
    works, groups, own = [], {}, []
    people = {}
    patterns = compile_topics(topics)
    for w in archive.get("items", []):
        snap = snapshots[w["id"]]
        if not snap.get("synced_at"):
            continue
        iid = w["id"]
        works.append({"item_id": iid, "label": w["title"], "source_title": w["title"]})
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
            items.append({**r, "ctime": 0, "avatar": "", "item_id": iid, "first_seen": 0})
        # The web page gives a day, so minute-level burst detection is unavailable.
        classified = classify_comments(items, 0, replied, set(), patterns, detect_bursts=False)
        for c in classified:
            c["_who"] = c["_uid"]
        groups[iid] = classified
    for items in groups.values():
        for c in items:
            c["fan"] = len(people.get(c["_who"], set())) >= 2
    return works, groups, own[:20]


def xhs_board(archive, snapshots, topics_config, follow, seen):
    account = archive.get("account") or {}
    _, groups, _ = xhs_audience(archive, snapshots, topics_config)
    works, stream, topics, followups = [], [], Counter(), []
    for note in archive.get("items", []):
        iid = note["id"]
        snap = snapshots[iid]
        new_ids = {r["cid"] for r in snap.get("rows", []) if r.get("first_seen", 0) > seen.get(iid, 0)}
        rows = [c for c in groups.get(iid, []) if not c["is_me"] and not c["emoji_only"] and not c["batchy"]]
        for row in rows:
            item = {"cid": row["cid"], "item": iid, "nick": row["nick"], "text": row["text"], "ctime": 0,
                    "new": row["cid"] in new_ids, "q": bool(row["is_q"]), "open": bool(row["is_q"] and not row["my_reply"])}
            stream.append(item)
            topics.update(row["topics"])
            if follow.get(row["cid"]) == iid:
                followups.append(item)
        works.append({"item_id": iid, "label": note["title"], "source_title": note["title"], "auto": True,
                      "total": compact_count(note.get("comments")), "polled": snap.get("synced_at"), "stored": len(rows),
                      "new": sum(c["cid"] in new_ids for c in rows), "unanswered": sum(bool(c["is_q"] and not c["my_reply"]) for c in rows)})
    series = archive.get("follower_history") or []
    ts = archive.get("synced_at")
    daily = follower_daily(series)
    return {"platform": "xiaohongshu", "me": {"nickname": account.get("name") or "小红书", "works": len(works)},
            "followers": {"current": account.get("followers"), "series": series, "daily": daily, "since": series[0][0] if series else None,
                          "today": daily[-1]["delta"] if daily and daily[-1]["day"] == time.strftime("%Y-%m-%d") else None},
            "now": int(time.time()), "works": works, "stream": stream[:40], "questions": [c for c in stream if c["open"]], "new_comments": [c for c in stream if c["new"]],
            "followups": followups, "stored": len(stream), "insights": {"total": len(stream),
            "topics": [{"name": name, "n": count} for name, count in topics.most_common(6)]},
            "poll": {"last_any": ts, "tasks": {"followers": {"last": ts, "every": 300}}}}
