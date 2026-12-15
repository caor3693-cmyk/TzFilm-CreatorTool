"""Offline regressions for account isolation, monitoring and uncertain submissions."""
import io
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platform_bridge as bridge
import server as s
import storage

db = s.db
accounts = s.platforms
NOW = 1797249600
VIDEO = "7000000000000000001"
OTHER = "7000000000000000002"
NOTE = "a" * 24
SECOND = "b" * 24
WORK = dict(aweme_id=VIDEO, published_at=NOW - 14400, title="作品 A", status="published", comment_count=0)
POST = dict(id=NOTE, title="笔记", comments="1")


def catalog(browser, site, items, owner="A"):
    archive = {"items": [w.copy() for w in items]}
    if site == "douyin":
        archive["owner"] = owner
    else:
        archive["account"] = {"id": owner}
    with patch.object(bridge, "read_archive", return_value=archive):
        return accounts.read({"profile": browser, "platform": site})


def comment():
    return {"cid": "1", "text": "请问什么时候更新？", "digg_count": 1,
            "create_time": NOW - 5, "user": {"nickname": "观众", "sec_uid": "fixture"}}


def xcomment(i, day):
    return dict(cid=f"{i:024x}", parent="", date=day, text="请问有目录吗？", digg=1,
                nick="读者", is_me=False, uid=f"uid{i}", first_seen=0)


def xsnap(key, rows):
    db.set(f"xhs:comments:B:{key}", {"rows": rows, "total": len(rows), "synced_at": NOW - 8 * 86400})


class RepairTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        for obj, attr in [(socket.socket, "connect"), (subprocess, "Popen"), (s.GATE, "run"),
                          (bridge, "command"), (bridge, "read_archive"), (s.deepseek, "chat"), (s.deepseek, "key")]:
            stack.enter_context(patch.object(obj, attr, side_effect=AssertionError("Unexpected external call: " + attr)))
        self.temp = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.object(s, "DATA_DIR", self.temp))
        stack.enter_context(patch.object(s, "DB_PATH", str(Path(self.temp) / "test.db")))
        stack.enter_context(patch.object(time, "time", return_value=NOW))
        stack.enter_context(patch.dict(s._browser_account, clear=True))
        db.open(s.DB_PATH)
        stack.callback(db.close)

    def test_legacy_db_keeps_labels_and_uses_last_catalog(self):
        db.close()
        path = str(Path(self.temp) / "legacy.db")
        old = [col for col in storage.ADD_COLUMNS if col[1] not in ("publication_state", "published_at")]
        with patch.object(storage, "ADD_COLUMNS", old):
            db.open(path)
            db.execute("INSERT INTO works(item_id,created,label,ord,seen) VALUES(?,?,?,?,?)",
                       (VIDEO, NOW-100, "旧名", 0, 123))
            db.set("opencli:last_profile", "A")
            db.set("opencli:A:douyin", {"items": [dict(WORK, published_at=NOW+1200, status="scheduled")]})
            db.close()
        db.open(path)
        w = s.api_state({})["works"][0]
        self.assertEqual((w["published"], w["scheduled"], w["auto"]), (NOW+1200, True, False))
        self.assertNotIn(VIDEO, s.recent_items())
        with patch.object(bridge, "read_archive", return_value={"owner": "A", "items": [WORK]}), \
                patch.object(s, "browser_read", return_value=[dict(owner="A", nickname="A", followers=100)]):
            self.assertTrue(s.task_profile()[0])
        self.assertIn(VIDEO, s.recent_items())
        row = db.one("SELECT * FROM works WHERE item_id=?", (VIDEO,))
        self.assertEqual((row["label"], row["seen"], row["published_at"]), ("旧名", 123, WORK["published_at"]))

    def test_account_isolation(self):
        catalog("A", "douyin", [WORK])
        wrong = catalog("B", "douyin", [dict(WORK, aweme_id=OTHER)], owner="B")
        self.assertEqual(wrong[0], 409)
        self.assertEqual(catalog("B", "douyin", [WORK], owner="B")[0], 409)
        catalog("B", "xiaohongshu", [POST], owner="B")
        self.assertEqual(accounts.preferred_profile(), "A")
        self.assertEqual(accounts.preferred_profile("xiaohongshu"), "B")
        with patch.object(s, "browser_read", return_value=[dict(owner="A", nickname="A", followers=100)]) as read:
            self.assertTrue(s.task_profile()[0] and s.task_followers()[0])
            self.assertEqual(read.call_args.kwargs["profile"], "A")
        s._browser_account.clear()
        with patch.object(s, "browser_read", return_value=[dict(owner="B", nickname="B", followers=800)]):
            self.assertFalse(s.task_profile()[0] or s.task_followers()[0])
        state = s.api_state({})
        self.assertEqual(state["me"]["nickname"], "A")
        self.assertEqual([r[1] for r in state["followers"]["series"]], [100])
        self.assertEqual(catalog("B", "xiaohongshu", [POST], owner="C")[0], 409)

    def test_changed_estimate_cannot_enqueue(self):
        catalog("B", "xiaohongshu", [POST], owner="B")
        estimate = s.api_an_estimate({"kind": "mine", "params": {"platform": "xiaohongshu", "local_only": True}})
        self.assertEqual(estimate["params"]["profile"], "B")
        catalog("C", "xiaohongshu", [dict(POST, id=SECOND)], owner="C")
        with patch.object(s.analysis_jobs, "submit") as enqueue:
            result = s.api_an_start({"kind": "mine", "confirmed": True, "params": estimate["params"]})
            self.assertEqual(result[0], 400)
            enqueue.assert_not_called()
        for method in [accounts.start_xhs_sync, accounts.label_xhs, accounts.follow_xhs,
                       accounts.mark_xhs_seen, accounts.reply_xhs]:
            self.assertEqual(method({"profile": "B"})[0], 409)

    def test_schedule_change_then_publication(self):
        for offset in [3600, 7200, -1200]:
            status = "scheduled" if offset > 0 else "published"
            work = dict(WORK, aweme_id=OTHER, created_at=NOW - 5000, published_at=NOW + offset, status=status)
            catalog("A", "douyin", [WORK, work])
            latest = s.api_state({})["works"][0]
            self.assertEqual(latest["item_id"], OTHER)
            self.assertEqual(latest["created"], NOW - 5000)
            self.assertEqual(latest["published"], NOW + offset)
            self.assertEqual(latest["scheduled"], offset > 0)
            self.assertEqual(latest["auto"], offset < 0)
            self.assertIn(VIDEO, s.recent_items())
            if offset > 0:
                self.assertEqual(s.api_refresh({"what": "item", "item": OTHER})[0], 409)

    def test_empty_list_without_total_is_a_baseline(self):
        catalog("A", "douyin", [WORK])
        for rows in [[], [comment()]]:
            data = dict(ok=True, data=dict(comments=rows))
            with patch.object(s, "comment_page", return_value=data):
                self.assertTrue(s.refresh_comments(VIDEO)[0])
        self.assertEqual(s.api_state({})["works"][0]["new_q"], 1)

    def test_first_comment_and_comparable_samples(self):
        catalog("A", "douyin", [WORK])
        for offset, rows in [(-600, []), (0, [comment()]), (360, [comment()])]:
            result = {"ok": True, "data": {"comments": rows, "total": len(rows)}}
            with patch.object(s, "comment_page", return_value=result), patch.object(time, "time", return_value=NOW + offset):
                self.assertTrue(s.refresh_comments(VIDEO)[0])
                w = s.api_state({})["works"][0]
                self.assertEqual((w["new"], w["new_q"], w["stored"]), (len(rows),) * 3)
        catalog("A", "douyin", [dict(WORK, comment_count=5)])
        with patch.object(time, "time", return_value=NOW + 400):
            w = s.api_state({})["works"][0]
            self.assertEqual(w["total"], 5)
            self.assertEqual(w["grow"], {"span": 960, "d": 1})
            s.api_seen({"item": VIDEO})
            self.assertEqual(s.api_state({})["works"][0]["new_q"], 0)
        growth = s.audience_metrics.comment_growth
        self.assertIsNone(growth([[NOW, 1], [NOW, 2]], NOW))
        self.assertIsNone(growth([[NOW - 90000, 1], [NOW, 2]], NOW))
        self.assertIsNone(growth([[NOW - 90001, 1], [NOW - 90000, 2]], NOW))

    def test_xhs_scope_and_labels(self):
        archive = catalog("B", "xiaohongshu", [dict(POST, comments="40"), dict(POST, id=SECOND, title="第二篇"),
                                             dict(POST, id="c" * 24), dict(POST, id="d" * 24, scheduled=True)])
        xsnap(NOTE, [xcomment(i, "2026-11-01") for i in range(40)])
        xsnap(SECOND, [xcomment(100, "2026-12-05")])
        archive["items"][1]["comment_history"] = [[NOW - 3 * 86400, 0], [NOW, 1]]
        db.set("opencli:B:xiaohongshu", archive)
        for label in ["商单 第二篇", ""]:
            accounts.label_xhs({"item": SECOND, "label": label})
            board = s.xhs_board({})
            c = board["coverage"]
            self.assertEqual((c["published"], c["sampled"], c["stale"], c["scheduled"]), (3, 2, 2, 1))
            self.assertEqual(len(board["stream"]), 40)
            self.assertEqual(board["stream"][0]["item"], SECOND)
            self.assertIsNone(board["works"][1]["grow"])
            task = s.Task(None, "mine", {"platform": "xiaohongshu", "profile": "B", "local_only": True})
            blocks = s.run_mine(task)[2]
            self.assertIn("2 篇已超过 24 小时", blocks[-1]["text"])
            self.assertEqual(next(b["rows"][1]["name"] for b in blocks if b["t"] == "bars"), label or "第二篇")
            self.assertEqual(any(b.get("title", "").startswith("商单和自己") for b in blocks), bool(label))

    def test_xhs_busy_and_zero_confirmation(self):
        catalog("B", "xiaohongshu", [dict(POST, comments="0"), dict(POST, id=SECOND, scheduled=True)])
        old = dict(xcomment(1, "2026-12-05"), first_seen=NOW - 100)
        xsnap(NOTE, [old])
        accounts.follow_xhs({"item": NOTE, "cid": old["cid"], "on": True})
        accounts.mark_xhs_seen({"item": NOTE})
        self.assertEqual(s.xhs_board({})["coverage"]["pending_zero"], 1)
        with accounts._sync_lock, patch.object(s.threading, "Thread") as start:
            busy = accounts.start_xhs_sync({})
            self.assertFalse(busy["started"])
            self.assertIn("没有排队", busy["message"])
            start.assert_not_called()
        for data in [dict(error="中断"), dict(rows=[], total=1), dict(rows=[dict(old)], total=1), dict(rows=[], total=0)]:
            self.assertTrue(accounts._sync_lock.acquire(False))
            with patch.object(bridge, "command", return_value=[dict(data, id=NOTE)]) as read:
                accounts._run_xhs_sync("B", incremental=True)
                args = read.call_args.args[0]
                self.assertEqual(args[args.index("--ids") + 1], NOTE)
            snapshot = accounts.xhs_snapshot("B", NOTE)
            self.assertEqual(snapshot["rows"], [] if data.get("total") == 0 else [old])
            board = s.xhs_board({})
            self.assertEqual(board["coverage"]["pending_zero"], 0 if data.get("total") == 0 else 1)
            self.assertEqual(len(board["followups"]), 0 if data.get("total") == 0 else 1)
            self.assertEqual(accounts.xhs_seen("B")[NOTE], NOW - 8 * 86400)

    def test_unknown_receipt_survives_resubmission(self):
        def send(**overrides):
            data = dict(platform="xiaohongshu", operation="publish", title="样例", content="正文",
                        confirmed=True, profile="B", files=[dict(kind="image", size=1, ext=".png")])
            data.update(overrides)
            header = json.dumps(data).encode()
            packet = len(header).to_bytes(4, "big") + header + b"x"
            return bridge.receive_submission(self.temp, io.BytesIO(packet), Mock(), len(packet), "application/octet-stream")

        outcomes = [[{"status": "unknown"}], bridge.BridgeError(504, "超时"), [{"status": "发布成功"}]]
        with patch.object(bridge, "launcher", return_value=["stub"]), patch.object(bridge, "command", side_effect=outcomes) as post:
            self.assertEqual(send(title="")[0], 400)
            status, problem = send()
            self.assertEqual((status, problem["reason"]), (502, "receipt_unknown"))
            self.assertEqual(send()[0], 409)
            self.assertEqual(send(title=" 样例 ", topics="", schedule="disabled")[0], 409)
            self.assertEqual(post.call_count, 1)
            status, timeout = send(retry_of=problem["retry_of"])
            self.assertEqual(status, 504)
            self.assertEqual(send(retry_of=problem["retry_of"])[0], 409)
            self.assertEqual(send()[0], 409)
            self.assertEqual(post.call_count, 2)
            self.assertIn("成功", send(retry_of=timeout["retry_of"])["message"])
            self.assertFalse(list(Path(self.temp).glob("pending-submissions/*.pending")))

    def test_radar_comment_coverage_export(self):
        empty = {"ok": True, "data": {"comments": [], "total": 0}}
        failed = {"ok": False, "error": {"message": "模拟读取失败"}}
        sample = {"ok": True, "data": {"comments": [comment()], "total": 1}}
        for i, (replies, success) in enumerate([([empty, empty], 2), ([failed, sample], 1), ([failed, failed], 0)]):
            vids = [str(int(VIDEO) + 2 * i + off) for off in range(2)]
            for vid in vids:
                s.research_cache.save_video({"id": vid, "title": "样本", "likes": 100, "author": "示例作者"}, "")
            task = s.Task(None, "radar", dict(keywords=["示例"], days=7, n=10, selected=vids))
            with patch.object(s.deepseek, "key", return_value=("", None)), patch.object(s, "comment_page", side_effect=replies):
                report = s.run_radar(task)
            rid = s.analysis_jobs.insert_report(task, report)
            output = s.api_an_report_export({"id": rid})["markdown"]
            self.assertIn(f"计划 2 条作品，成功 {success} 条，失败 {2-success} 条", output)
            self.assertEqual("不能判断观众提问" in output, success == 0)
            self.assertEqual("请问什么时候更新" in output, success == 1)

    def test_compact_summary_keeps_evidence_and_ignores_unsupported_claims(self):
        obj = dict(summary="概述", clusters=[dict(name="分类", videos=[1])],
                   suggestions=[dict(title="示例方向")], audience=dict(questions=["缺少评论证据"]))
        local = [{"t": "stats"}, {"t": "items", "items": [{"title": "作者", "vids": [VIDEO]}]},
                 {"t": "videos", "items": [{"vid": VIDEO, "digest": "已提炼的角度"}]},
                 {"t": "note", "text": "没有可用评论样本"}]
        result = s.radar_summary_blocks(obj, local, {VIDEO: dict(author="作者", likes=50)},
                                        {"has_comments": False, "has_previous": False})
        self.assertFalse(any(b.get("title") == "观众在关注什么" for b in result))
        authors = next(b for b in result if b.get("title") == "博主们各自在讲什么")
        self.assertEqual(authors["items"][0]["text"], "已提炼的角度")
        self.assertIn(local[-1], result)

    def test_classification_cache_follows_committed_data(self):
        catalog("A", "douyin", [WORK])
        s.store_page(VIDEO, [comment()], "", NOW)
        db.execute("UPDATE works SET polled=?", (NOW,))
        def row():
            return s.api_comments({"item": VIDEO})["comments"][0]

        with patch.object(s, "classify_comments", wraps=s.classify_comments) as classify:
            self.assertEqual(s.api_state({})["works"][0]["new_q"], 1)
            self.assertTrue(row()["is_new"])
            self.assertEqual(classify.call_count, 1)
            s.api_seen({"item": VIDEO})
            self.assertFalse(row()["is_new"])
            db.execute("INSERT INTO followups(cid,item_id,done) VALUES('1',?,0)", (VIDEO,))
            self.assertTrue(row()["followup"])
            db.set("topics", [{"name": "催更", "words": ["更新"]}])
            self.assertEqual(row()["topics"], ["催更"])
            with self.assertRaisesRegex(RuntimeError, "rollback"):
                with db.transaction():
                    db.execute("UPDATE comments SET text='暂存'")
                    self.assertEqual(row()["text"], "暂存")
                    raise RuntimeError("rollback")
            self.assertEqual(row()["text"], comment()["text"])
            db.execute("INSERT INTO my_replies(parent_cid,text,ts,item_id) VALUES('1','已回复',?,?)", (NOW, VIDEO))
            self.assertEqual(s.api_state({})["works"][0]["unanswered"], 0)
            self.assertEqual(row()["my_reply"], "已回复")
            db.close()
            db.open(str(Path(self.temp) / "another.db"))
            self.assertEqual(s.api_comments({"item": VIDEO})["comments"], [])

    def test_state_queries_are_batched(self):
        def count_reads():
            seen = []
            db._connection.set_trace_callback(lambda sql: seen.append(sql.split()[0].upper()))
            try:
                s.api_state({})
            finally:
                db._connection.set_trace_callback(None)
            return seen.count("SELECT") + seen.count("WITH")

        catalog("A", "douyin", [WORK])
        before = count_reads()
        db.executemany("INSERT INTO works(item_id,created,ord,polled,total) VALUES(?,?,?,?,?)",
                       [(str(2000 + i), NOW - i, i + 1, NOW, 12) for i in range(117)])
        db.executemany("INSERT INTO comment_totals(item_id,ts,total) VALUES(?,?,?)",
                       [(str(2000 + i), NOW - t, 12) for i in range(117) for t in (0, 360)])
        db.executemany("INSERT INTO comments(cid,item_id,text,digg,ctime,nick,avatar,reply_n,first_seen,is_me,uid) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       [(str(1000+i), str(2000+i%117), "请问怎样选教材？", 1, NOW-i, "读者", "", 0, NOW, 0, str(i%634))
                        for i in range(1402)])
        after = count_reads()
        self.assertEqual(before, after)
        print(f"State SQL reads: 1 work = {before}, 118 works and 1402 comments = {after}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
