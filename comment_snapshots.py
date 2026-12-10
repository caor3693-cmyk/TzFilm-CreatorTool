"""Collect a bounded sample and retain comment snapshots with their AI summaries."""

import json
import time

from douyin_result import biz_ok, body, err_text


VC_CAP = 300          # 每条视频最多拉多少条一级评论。评论按热度排，前几页最有代表性
VC_KEEP = 3           # 每条视频留最近几次快照


def collect_douyin_comments(vid, read_page, job):
    """Read at most six pages; return the partial sample and its reason on a later page failure."""
    cursor, rows, seen, total, note = "0", [], set(), None, ""
    for page in range(1, VC_CAP // 50 + 1):
        job.update(page=page, state="running")
        result = read_page(["comment", "list", "--video-id", vid, "--page-size", "50", "--page-token", cursor])
        if not biz_ok(result):
            message = err_text(result)
            if not rows:
                raise RuntimeError(message or "没拿到评论")
            note = f"拉到第 {page} 页时出错了，只分析了前面拿到的：{message}"[:200]
            break
        data = body(result) or {}
        total = data.get("total", total)
        comments = data.get("comments") or []
        for comment in comments:
            cid = str(comment.get("cid") or "")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            user = comment.get("user") or {}
            rows.append({"cid": cid, "text": comment.get("text") or "", "digg": int(comment.get("digg_count") or 0),
                         "ctime": int(comment.get("create_time") or 0), "nick": user.get("nickname") or "",
                         "u": str(user.get("sec_uid") or ""), "replies": len(comment.get("reply_comment") or [])})
        job.update(fetched=len(rows), total=total)
        following = str(data.get("cursor"))
        if len(rows) >= VC_CAP or not data.get("has_more") or not comments or following == cursor:
            break
        cursor = following
    return rows[:VC_CAP], total, note


class CommentSnapshots:
    def __init__(self, db):
        self._db = db

    def latest(self, vid):
        return self._db.one("SELECT * FROM vc_snapshots WHERE vid=? ORDER BY ts DESC, id DESC LIMIT 1", (vid,))

    def save(self, vid, meta, rows, total, note=""):
        with self._db.transaction():
            snapshot_id = self._db.execute(
                """INSERT INTO vc_snapshots(vid, ts, total, fetched, title, author, link, likes, note, data)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (vid, int(time.time()), total if isinstance(total, int) else None, len(rows),
                 meta["title"], meta["author"], meta["link"], meta["likes"], note,
                 json.dumps(rows, ensure_ascii=False, separators=(",", ":"))),
            )
            old = self._db.query("SELECT id FROM vc_snapshots WHERE vid=? ORDER BY ts DESC, id DESC LIMIT -1 OFFSET ?",
                                 (vid, VC_KEEP))
            for row in old:
                self._db.execute("DELETE FROM vc_ai WHERE snapshot_id=?", (row["id"],))
                self._db.execute("DELETE FROM vc_snapshots WHERE id=?", (row["id"],))
            return self._db.one("SELECT * FROM vc_snapshots WHERE id=?", (snapshot_id,))

    def delete(self, vid):
        with self._db.transaction():
            self._db.execute("DELETE FROM vc_ai WHERE vid=?", (vid,))
            self._db.execute("DELETE FROM vc_snapshots WHERE vid=?", (vid,))

    def catalog(self):
        return self._db.query("""SELECT s.* FROM vc_snapshots s JOIN (SELECT vid, MAX(id) AS id FROM vc_snapshots GROUP BY vid) m
                    ON m.id = s.id ORDER BY s.ts DESC""")

    def timestamps(self, vid):
        return [r["ts"] for r in self._db.query("SELECT ts FROM vc_snapshots WHERE vid=? ORDER BY ts DESC", (vid,))]

    def set_title(self, vid, title, *, author=None):
        if author is None:
            self._db.execute("UPDATE vc_snapshots SET title=? WHERE vid=?", (title, vid))
        else:
            self._db.execute("UPDATE vc_snapshots SET title=?, author=? WHERE vid=?", (title, author, vid))

    def summary(self, snapshot_id):
        r = self._db.one("SELECT * FROM vc_ai WHERE snapshot_id=? ORDER BY ts DESC, id DESC LIMIT 1", (snapshot_id,))
        if not r:
            return None
        return {"ts": r["ts"], "model": r["model"], "prompt_tokens": r["prompt_tokens"],
                "completion_tokens": r["completion_tokens"], "cache_tokens": r["cache_tokens"], "cost": r["cost"],
                "sent": r["sent"], "result": json.loads(r["data"])}


    def save_summary(self, snapshot, result, *, model, usage, cost, sent, ts):
        snapshot_id = snapshot["id"]
        with self._db.transaction():
            if not self._db.one("SELECT 1 FROM vc_snapshots WHERE id=?", (snapshot_id,)):
                return None
            self._db.execute(
                """INSERT INTO vc_ai(snapshot_id, vid, ts, model, prompt_tokens, completion_tokens, cache_tokens,
                   cost, sent, data) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (snapshot_id, snapshot["vid"], ts, model, usage["prompt"], usage["completion"], usage["cache"],
                 cost, sent, json.dumps(result, ensure_ascii=False)),
            )
            self._db.execute("""DELETE FROM vc_ai WHERE snapshot_id=? AND id NOT IN
                                (SELECT id FROM vc_ai WHERE snapshot_id=? ORDER BY ts DESC, id DESC LIMIT 3)""",
                             (snapshot_id, snapshot_id))
            return self.summary(snapshot_id)
