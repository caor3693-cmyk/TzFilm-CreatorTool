"""Platform routing and report isolation with an isolated database and no external writes."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import xhs_research
from work_references import note_key


class XiaohongshuWorkspace(unittest.TestCase):
    def test_account_research_and_platform_isolation(self):
        with tempfile.TemporaryDirectory() as folder:
            server.DATA_DIR = folder
            server.DB_PATH = str(Path(folder) / "dashboard.db")
            server.db_init()
            profile = "sample-browser"
            key = "abc123" * 4
            link = f"https://www.xiaohongshu.com/explore/{key}?xsec_token=example"
            def external(selected, action, *args):
                self.assertEqual(selected, profile)
                if action == "search":
                    return [{"title": "考研数学复盘", "author": "样本", "likes": "1.2万", "url": link}]
                if action == "note":
                    return [{"field": "title", "value": "考研数学复盘"}, {"field": "content", "value": "复盘方法"}]
                self.assertEqual(action, "comments")
                return [{"text": "怎么复盘？", "author": "读者", "likes": "1"}]
            with patch.object(xhs_research, "read", side_effect=external), patch.object(server, "analysis_cli", side_effect=AssertionError("串到抖音")), patch.object(server.platforms, "preferred_profile", return_value=profile):
                for kind, fields in (("radar", {"keywords": "考研", "n": 10}), ("pulse", {}), ("bench", {"vids": [link]})):
                    estimate = server.api_an_estimate({"kind": kind, "params": {"platform": "xiaohongshu", "local_only": True, **fields}})
                    params, error = server.an_params(kind, estimate["params"])
                    self.assertIsNone(error)
                    task = server.Task(-1, kind, params)
                    title, report_key, blocks, videos = server.run_analysis_report(task)
                    self.assertIn("xhs-" + key, videos)
                    self.assertTrue(report_key.startswith("小红书:"))
                    self.assertEqual(task.ai_calls, 0)
                    server.analysis_jobs.insert_report(task, (title, report_key, blocks, videos))
                    self.assertEqual(len(server.api_an_reports({"kind": kind, "platform": "xiaohongshu"})["reports"]), 1)
                    self.assertFalse(server.api_an_reports({"kind": kind})["reports"])
                    def latest_brief():
                        return next(r["report"] for r in server.api_brief({"platform": "xiaohongshu"})["reports"] if r["kind"] == kind)
                    self.assertEqual(latest_brief()["key"], report_key)
                    with patch.object(server.platforms, "preferred_profile", return_value="other-browser"):
                        self.assertFalse(server.api_an_reports({"kind": kind, "platform": "xiaohongshu"})["reports"])
                        self.assertIsNone(latest_brief())
                        self.assertIn(report_key, [r["key"] for r in server.api_an_reports({})["reports"]])
                opts = {"platform":"xiaohongshu", "keywords":"考研", "n":10, "local_only":True}
                preview = server.api_radar_candidates({"params":opts})
                self.assertEqual([v["id"] for v in preview["items"]], ["xhs-"+key])
                self.assertIsNotNone(server.an_params("radar", {**opts, "selected":[]})[1])
                self.assertIsNotNone(server.an_params("radar", {**opts, "selected":["unlisted"]})[1])
                other = "xhs-" + "123abc" * 4
                server.research_cache.save_video({"id":other, "title":"未勾选的笔记", "link":"https://www.xiaohongshu.com/explore/"+other[4:], "likes":1}, "")
                server.research_cache.save_search(f"小红书:{profile}:考研", 7, ["xhs-"+key,other], ended=True)
                manual, err = server.an_params("radar", {**opts, "selected":["xhs-"+key]})
                self.assertIsNone(err)
                with patch.object(server, "search_videos", side_effect=AssertionError("人工筛选后又搜索")):
                    _, _, blocks, videos = server.run_analysis_report(server.Task(-1, "radar", manual))
                self.assertEqual(list(videos), manual["selected"])
                self.assertTrue(any("勾选" in b.get("text", "") for b in blocks))
                item = server.api_search({"platform": "xiaohongshu", "q": "考研", "kind": "all"})["items"][0]
                self.assertEqual(item["likes"], 12000)
                self.assertTrue(server.api_idea({"add": item})["ok"])
                self.assertEqual(len(server.api_ideas({"platform": "xiaohongshu"})["ideas"]), 1)
                self.assertFalse(server.api_ideas({})["ideas"])
                self.assertIsNone(note_key("https://example.com/explore/" + key))
                self.assertEqual(server.api_ideas_export({"platform": "xiaohongshu"})["n"], 1)
                server.platforms._save_browser_snapshot(profile, "xiaohongshu", {"account": {"id": "creator", "name": "考研博主", "followers": 88}, "items": [{"id": key, "title": "数学复盘", "comments": "1"}]})
                row = {"cid": "reader-q", "nick": "读者", "text": "数学该怎么复盘？", "uid": "reader", "digg": 1, "is_me": False, "parent": "", "first_seen": 90}
                server.db.set(f"xhs:comments:{profile}:{key}", {"synced_at": 100, "rows": [row], "total": 1})
                self.assertTrue(server.platforms.follow_xhs({"item": key, "cid": row["cid"], "on": True})["ok"])
                with patch.object(server.platforms, "xhs_snapshot", wraps=server.platforms.xhs_snapshot) as snapshots:
                    board = server.xhs_board({})
                    snapshots.assert_called_once_with(profile, key)
                self.assertEqual(board["followers"]["current"], 88)
                self.assertEqual(board["followers"]["series"][-1][1], 88)
                self.assertEqual(board["new_comments"], board["followups"])
                self.assertEqual(board["questions"][0]["cid"], row["cid"])
                self.assertTrue(server.platforms.mark_xhs_seen({"item": key})["ok"])
                self.assertEqual(server.xhs_board({})["new_comments"], [])
                before = server.platforms.browser_snapshot(profile, "xiaohongshu")
                history_key = f"xhs:followers:{profile}:creator"
                history = server.db.get(history_key)
                save = server.db.set
                def interrupt(key, value):
                    if key.startswith("opencli:"):
                        raise RuntimeError("模拟目录写入失败")
                    save(key, value)
                with patch.object(server.db, "set", side_effect=interrupt), self.assertRaises(RuntimeError):
                    server.platforms._save_browser_snapshot(profile, "xiaohongshu", {"account": {"id": "creator", "followers": 99}})
                self.assertEqual(server.db.get(history_key), history)
                self.assertEqual(server.platforms.browser_snapshot(profile, "xiaohongshu"), before)
                server.db.close()


if __name__ == "__main__":
    unittest.main()
