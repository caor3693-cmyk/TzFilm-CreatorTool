"""The local idea collection, its search history, and transcript-aware export."""

import time

from input_values import fmt_wan, to_int
from work_references import NOTE_ID, https_only, note_key, share_link


class IdeaLibrary:
    def __init__(self, db):
        self._db = db

    def count(self):
        return self._db.one("SELECT COUNT(*) AS n FROM ideas")["n"]

    def metadata(self, vid):
        return self._db.one("SELECT title, author, link, likes FROM ideas WHERE vid=?", (vid,))

    def _rows(self, xhs, *, full_text=False):
        extra = ", t.text AS transcript" if full_text else ""
        return self._db.query(
            f"""SELECT i.vid, i.kind, i.title, i.author, i.likes, i.duration, i.ctime, i.link, i.cover,
                       i.note, i.keyword, i.ts, t.chars AS text_chars, t.ts AS text_ts{extra}
                FROM ideas i LEFT JOIN transcripts t ON t.vid=i.vid
                WHERE (i.kind IS 'xhs')=? ORDER BY i.ts DESC, i.id DESC""", (int(xhs),)
        )

    def view(self, xhs, analyses):
        analyses = [a for a in analyses if bool(NOTE_ID.fullmatch(a["vid"])) == xhs]
        by_vid = {a["vid"]: a for a in analyses}
        ideas = [{**row, "analysis": by_vid.get(row["vid"])} for row in self._rows(xhs)]
        history = [dict(row) for row in self._db.query(
            """SELECT q,kind,sort,period,MAX(ts) AS ts FROM searches
               WHERE (kind LIKE 'xhs:%')=? GROUP BY q,kind ORDER BY ts DESC LIMIT 12""", (int(xhs),)
        )]
        for row in history:
            row["kind"] = row["kind"].removeprefix("xhs:")
        return {"ideas": ideas, "history": history, "analyses": analyses}

    def add(self, item, keyword, *, demo, note="", ts=None):
        vid = str(item.get("id") or "")
        xhs = bool(NOTE_ID.fullmatch(vid))
        if not vid.isdigit() and not (xhs and note_key(item.get("link")) == vid):
            return "这条没法收藏"
        kind = "xhs" if xhs else "note" if item.get("kind") == "note" else "video"
        link = https_only(item.get("link")) or ("" if demo else share_link(vid))
        with self._db.transaction():
            if self.count() >= 500:
                return "选题库最多存 500 条，先清一清"
            self._db.execute(
                """INSERT OR IGNORE INTO ideas(vid, kind, title, author, likes, duration, ctime,
                   link, cover, note, keyword, ts) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (vid, kind, str(item.get("title") or "")[:300], str(item.get("author") or "")[:60],
                 to_int(item.get("likes")), to_int(item.get("duration")), to_int(item.get("ctime")),
                 link, https_only(item.get("cover")), note, str(keyword or "").strip()[:50],
                 int(time.time()) if ts is None else ts),
            )
        return None

    def remove(self, vid):
        self._db.execute("DELETE FROM ideas WHERE vid=?", (vid,))

    def set_note(self, vid, note):
        self._db.execute("UPDATE ideas SET note=? WHERE vid=?", (str(note or "").strip()[:300], vid))

    def record_search(self, keyword, kind, sort, period, n, *, xhs=False, ts=None):
        with self._db.transaction():
            self._db.execute("INSERT INTO searches(q,kind,sort,period,n,ts) VALUES(?,?,?,?,?,?)",
                             (keyword, "xhs:" + kind if xhs else kind, sort, period, n,
                              int(time.time()) if ts is None else ts))
            if not xhs and ts is None:
                # A live Douyin search trims the shared legacy history. Seed rows retain their dates.
                self._db.execute("DELETE FROM searches WHERE id <= (SELECT MAX(id) FROM searches) - 300")

    def clear_history(self, xhs):
        self._db.execute("DELETE FROM searches WHERE (kind LIKE 'xhs:%')=?", (int(xhs),))

    def export(self, xhs):
        rows = self._rows(xhs, full_text=True)
        day = lambda ts: time.strftime("%Y-%m-%d", time.localtime(ts)) if ts else "—"  # noqa: E731
        out = [f"# 选题库（{time.strftime('%Y-%m-%d %H:%M')} 导出）", "", f"共 {len(rows)} 条，来自抖音工作台。", ""]
        for n, r in enumerate(rows, 1):
            title = " ".join((r["title"] or "（没有标题）").split())
            out += [f"## {n}. {title}", ""]
            out.append(f"- 作者：{r['author'] or '—'}")
            if r["likes"] is not None:
                out.append(f"- 点赞：{fmt_wan(r['likes'])}")
            if r["ctime"]:
                out.append(f"- 发布：{day(r['ctime'])}")
            if r["duration"]:
                sec = round(r["duration"] / 1000)
                out.append(f"- 时长：{sec // 60}:{sec % 60:02d}")
            out.append(f"- 链接：{r['link'] or share_link(r['vid'])}")
            if r["keyword"]:
                out.append(f"- 搜索词：{r['keyword']}")
            out.append(f"- 收藏于：{day(r['ts'])}")
            if r["note"]:
                out.append(f"- 备注：{' '.join(r['note'].split())}")
            if r["transcript"]:
                out += ["", f"**文字稿**（{r['text_chars']} 字，抖音自动语音转写，会有错字）", "", r["transcript"]]
            out.append("")
        return {"markdown": "\n".join(out), "n": len(rows),
                "filename": f"选题库_{time.strftime('%Y-%m-%d')}.md"}
