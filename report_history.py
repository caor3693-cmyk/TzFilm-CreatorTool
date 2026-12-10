"""Read stored report history for the dashboard, comparison workflows and exports."""

import json
import re
import time

from input_values import cut, fmt_wan


AN_KINDS = {"radar": "赛道雷达", "bench": "对标分析", "mine": "我的观众", "pulse": "大盘风向"}
# 这两个页面改过名。库里早先存下的报告标题还是旧名字开头：给出去（接口、导出的 Markdown、文件名）时换成新名，库里的数据不动。
OLD_TITLES = (("我的账号", "我的观众"), ("注意力雷达", "大盘风向"))


# Headers include only the fields exposed in lists. Saved model inputs may be large.
_HEADER = """id, kind, key, title, ts, params, cli_calls, ai_calls, prompt_tokens, completion_tokens,
             cost, models, summary_state, COALESCE(length(radar_input), 0) > 0 AS can_resume"""


def show_title(title):
    """报告标题：开头是旧页面名的换成现在的叫法，其余原样。"""
    t = str(title or "")
    for old, new in OLD_TITLES:
        if t.startswith(old):
            return new + t[len(old):]
    return t


def report_head(r):
    return {"id": r["id"], "kind": r["kind"], "kind_name": AN_KINDS.get(r["kind"], r["kind"]), "key": r["key"],
            "title": show_title(r["title"]), "ts": r["ts"], "cli_calls": r["cli_calls"], "ai_calls": r["ai_calls"],
            "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"], "cost": r["cost"],
            "models": r["models"], "params": json.loads(r["params"] or "{}"),
            "summary_state": r["summary_state"], "can_resume": bool(r["can_resume"])}


def blocks_md(blocks, videos):
    """报告导出成 Markdown：一种块一种写法。"""
    out = []
    vname = lambda v: (lambda m: f"《{cut(m.get('title') or v, 40)}》（{m.get('author') or '未知'}，{fmt_wan(m.get('likes'))} 赞）")(videos.get(v) or {})  # noqa: E731
    for b in blocks:
        t = b.get("t")
        if b.get("title"):
            out += [f"## {b['title']}" + ("（AI 归纳）" if b.get("ai") else ""), ""]
        if b.get("note"):
            out += [b["note"], ""]
        if t in ("lead", "note"):
            out += [b.get("text") or "", ""]
        elif t == "stats":
            out += [f"- {i[0]}：{i[1]}" + (f"（{i[2]}）" if len(i) > 2 and i[2] else "") for i in b["items"]] + [""]
        elif t == "bars":
            for r in b["rows"]:
                out.append(f"- **{r['name']}**：{r['n']}{b.get('unit', '')}" + (f"，{r['sub']}" if r.get("sub") else ""))
                out += [f"  - {vname(v)}" for v in r.get("vids", [])[:3]]
            out.append("")
        elif t == "items":
            for i in b["items"]:
                out.append(f"- **{i['title']}**" + (f"：{i['text']}" if i.get("text") else "")
                           + (f"（{i['meta']}）" if i.get("meta") else "") + (f" ⚠️ {i['flag']}" if i.get("flag") else ""))
                out += [f"  - {vname(v)}" for v in i.get("vids", [])[:3]]
            out.append("")
        elif t == "suggest":
            for n, i in enumerate(b["items"], 1):
                out.append(f"{n}. **{i['title']}**" + (f" ⚠️ {i['flag']}" if i.get("flag") else ""))
                out += [f"   - {k}：{v}" for k, v in i.get("rows", []) if v]
            out.append("")
        elif t == "quotes":
            out += [f"- 「{cut(i['text'], 200)}」（{i['digg']} 赞）" for i in b["items"]] + [""]
        elif t == "faq":
            for i in b["items"]:
                out += [f"- **{i['q']}**" + (f"（大约 {i['n']} 人问过）" if i.get("n") else ""),
                        f"  - 回复草稿：{i['draft']}" if i.get("draft") else "  - （没有草稿）"]
            out.append("")
        elif t == "videos":
            for n, i in enumerate(b["items"], 1):
                m = videos.get(i["vid"]) or {}
                out.append(f"{n}. {cut(m.get('title') or i['vid'], 60)}｜{m.get('author') or '未知'}｜{fmt_wan(m.get('likes'))} 赞｜{m.get('link') or ''}")
                if i.get("digest"):
                    out.append(f"   - {i['digest']}")
            out.append("")
    return "\n".join(out)


def export_markdown(r):
    d = json.loads(r["data"])
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"]))
    title = show_title(r["title"])
    platform_name = "小红书" if json.loads(r["params"] or "{}").get("platform") == "xiaohongshu" else "抖音"
    head = [f"# {title}", "", f"- 类型：{AN_KINDS.get(r['kind'], r['kind'])}", f"- 生成时间：{stamp}",
            f"- 这次用了：{platform_name}接口 {r['cli_calls']} 次，AI {r['ai_calls']} 次"
            + (f"（{r['models']}，{r['prompt_tokens']} + {r['completion_tokens']} tokens"
               + (f"，约 ¥{r['cost']:.3f}" if r["cost"] is not None else "") + "）" if r["ai_calls"] else ""),
            "- 标了「AI 归纳」的部分是 DeepSeek 写的，其余数字是本机数出来的", ""]
    if r["summary_state"] == "partial":
        head.insert(2, "- 样本已保存，AI 汇总待补")
    slug = re.sub(r"[^0-9A-Za-z一-鿿]+", "", title)[:24] or str(r["id"])
    return {"markdown": "\n".join(head) + blocks_md(d["blocks"], d.get("videos") or {}),
            "filename": f"{slug}_{time.strftime('%Y-%m-%d', time.localtime(r['ts']))}.md"}


class ReportHistory:
    def __init__(self, db):
        self._db = db

    def _recent(self, kind, platform, profile, limit, *, include_data=False):
        columns = _HEADER + (", data" if include_data else "")
        return self._db.query(
            f"""SELECT {columns} FROM an_reports WHERE kind=?
               AND COALESCE(json_extract(params, '$.platform'), 'douyin')=?
               AND (?='douyin' OR json_extract(params, '$.profile')=?)
               ORDER BY ts DESC, id DESC LIMIT ?""",
            (kind, platform, platform, profile, limit),
        )

    def list(self, kind, platform, profile):
        if kind in AN_KINDS:
            rows = self._recent(kind, platform, profile, 40)
        else:
            rows = self._db.query(f"SELECT {_HEADER} FROM an_reports ORDER BY ts DESC, id DESC LIMIT 40")
        return [report_head(r) for r in rows]

    def brief(self, platform, profile):
        out = []
        for kind in AN_KINDS:
            rows = self._recent(kind, platform, profile, 1, include_data=True)
            if not rows:
                out.append({"kind": kind, "kind_name": AN_KINDS[kind], "report": None})
                continue
            r = rows[0]
            blocks = [] if r["summary_state"] == "partial" else json.loads(r["data"])["blocks"]
            lead = next((b["text"] for b in blocks if b["t"] == "lead"), "")
            sug = next((b for b in blocks if b["t"] == "suggest"), None)
            first = next((b for b in blocks if b["t"] in ("bars", "items") and b.get("title")), None)
            points = [i.get("name") or i.get("title") for i in (first.get("rows") or first.get("items") or [])[:4]] if first else []
            out.append({"kind": kind, "kind_name": AN_KINDS[kind], "report": {
                **report_head(r), "lead": lead, "points_title": first["title"] if first else "", "points": points,
                "suggestions": [i["title"] for i in sug["items"][:3]] if sug else []}})
        return out

    def _row(self, report_id):
        return self._db.one(f"SELECT {_HEADER}, data FROM an_reports WHERE id=?", (report_id,))

    def detail(self, report_id):
        row = self._row(report_id)
        if row:
            return {**report_head(row), **json.loads(row["data"])}

    def export(self, report_id):
        row = self._row(report_id)
        if row:
            return export_markdown(row)

    def previous_topics(self, kind, key, title):
        """找最近一份含指定主题的报告，跳过只有本机统计的报告。"""
        rows = self._db.query("SELECT data FROM an_reports WHERE kind=? AND key=? ORDER BY ts DESC, id DESC", (kind, key))
        for row in rows:
            for block in json.loads(row["data"]).get("blocks", []):
                if block.get("title") == title:
                    names = [item.get("name") or item.get("title") for item in block.get("rows", block.get("items", []))]
                    if names:
                        return names
        return []
