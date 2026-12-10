"""Storage contract for the reusable inputs to research reports."""

import json
import re
import time

from comment_analysis import URL_RE
from input_values import cut, to_int
from work_references import https_only, share_link


SEARCH_FRESH = 6 * 3600       # 同一个搜索 6 小时内直接用上次的结果
COMMENT_FRESH = 3 * 86400     # 评论缓存 3 天


def clean_transcript(text):
    return re.sub(r"\n\s*\n+", "\n", URL_RE.sub("", text or "")).strip()


class ResearchCache:
    def __init__(self, db):
        self._db = db

    def save_video(self, v, text):
        self._db.execute("""INSERT INTO vid_cache(vid, title, author, likes, duration, ctime, link, cover, text, ts) VALUES(?,?,?,?,?,?,?,?,?,?)
             ON CONFLICT(vid) DO UPDATE SET title=excluded.title, author=excluded.author, likes=excluded.likes,
               duration=excluded.duration, ctime=excluded.ctime, link=excluded.link, cover=excluded.cover, ts=excluded.ts,
               text=CASE WHEN LENGTH(excluded.text) >= LENGTH(COALESCE(vid_cache.text, '')) THEN excluded.text ELSE vid_cache.text END""",
          (v["id"], cut(v.get("title"), 300), str(v.get("author") or "")[:60], to_int(v.get("likes")), to_int(v.get("duration")),
           to_int(v.get("ctime")), https_only(v.get("link")) or share_link(v["id"]), https_only(v.get("cover")), text or "",
           int(time.time())))

    def transcript(self, vid):
        return self._db.one("SELECT text, chars, ts FROM transcripts WHERE vid=?", (vid,))

    def save_transcript(self, vid, text, *, seed_ts=None):
        chars = len(re.sub(r"\s", "", text))
        if text:
            # Warming the demo may fill a missing transcript, but must preserve an existing full copy.
            conflict = "REPLACE" if seed_ts is None else "IGNORE"
            ts = int(time.time()) if seed_ts is None else seed_ts
            self._db.execute(f"INSERT OR {conflict} INTO transcripts(vid, text, chars, ts) VALUES(?,?,?,?)",
                             (vid, text, chars, ts))
        return chars

    def video(self, vid):
        r = self._db.one("SELECT * FROM vid_cache WHERE vid=?", (vid,))
        return dict(r) if r else None

    def warm_demo_video(self, v, now):
        """Refresh a fixture's timestamp while preserving previously stored metadata."""
        self._db.execute("""INSERT INTO vid_cache(vid, title, author, likes, duration, ctime, link, cover, text, ts) VALUES(?,?,?,?,?,?,'','',?,?)
             ON CONFLICT(vid) DO UPDATE SET ts=excluded.ts""",
          (v["id"], v["title"], v["author"], v["likes"], v["duration"], v["ctime"], v["text"], now))

    @staticmethod
    def _search_key(keyword, days):
        return f"{keyword}|{days}"

    def search(self, kw, days, need):
        r = self._db.one("SELECT ts, data FROM search_cache WHERE key=?", (self._search_key(kw, days),))
        if r and time.time() - r["ts"] < SEARCH_FRESH:
            vids = json.loads(r["data"])
            if len(vids) >= need or (vids and vids[-1] == "#end"):
                return [v for v in vids if v != "#end"]
        return None

    def save_search(self, keyword, days, ids, *, ended):
        data = list(ids)
        if ended:
            data.append("#end")
        self._db.execute("INSERT OR REPLACE INTO search_cache(key, ts, data) VALUES(?,?,?)",
                         (self._search_key(keyword, days), int(time.time()), json.dumps(data)))

    def _fresh_comments(self, vid):
        return self._db.one("SELECT data FROM cm_cache WHERE vid=? AND ts>?", (vid, time.time() - COMMENT_FRESH))

    def has_comments(self, vid):
        return self._fresh_comments(vid) is not None

    def comments(self, vid):
        row = self._fresh_comments(vid)
        return json.loads(row["data"]) if row else None

    def save_comments(self, vid, comments):
        self._db.execute("INSERT OR REPLACE INTO cm_cache(vid, ts, data) VALUES(?,?,?)",
                         (vid, int(time.time()), json.dumps(comments, ensure_ascii=False)))

    def digest(self, vid):
        row = self._db.one("SELECT data FROM vid_ai WHERE vid=?", (vid,))
        return json.loads(row["data"]) if row else None

    def has_digest(self, vid):
        return self._db.one("SELECT 1 FROM vid_ai WHERE vid=?", (vid,)) is not None

    def save_digest(self, vid, model, digest):
        self._db.execute("INSERT OR REPLACE INTO vid_ai(vid, ts, model, data) VALUES(?,?,?,?)",
                         (vid, int(time.time()), model, json.dumps(digest, ensure_ascii=False)))
