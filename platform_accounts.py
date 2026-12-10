"""Own the selected browser, creator catalogues, and account-scoped snapshots."""

import hashlib
import threading
import time
from pathlib import Path

import platform_bridge
import weixin_drafts


_BROWSER_PLATFORMS = ("douyin", "xiaohongshu")
_PREFERRED_PROFILE = "opencli:last_profile"


def _browser_snapshot_key(profile, platform):
    return f"opencli:{profile}:{platform}"


def _weixin_snapshot_key(appid):
    return f"opencli:weixin:{appid}"


def _xhs_comments_key(profile, item):
    return f"xhs:comments:{profile}:{item}"


class PlatformAccounts:
    def __init__(self, db, data_dir, is_demo):
        self._db = db
        self._data_dir = data_dir
        self._is_demo = is_demo
        self._sync_lock = threading.Lock()
        self._reply_lock = threading.Lock()

    def preferred_profile(self):
        return self._db.get(_PREFERRED_PROFILE) if self._db.ready and not self._is_demo() else None

    def browser_snapshot(self, profile, platform):
        return self._db.get(_browser_snapshot_key(profile, platform)) if profile else None

    def _save_browser_snapshot(self, profile, platform, result, *, select=False):
        with self._db.transaction():
            if platform == "douyin" and select and not self._update_douyin_works(result["items"]):
                return 409, {"message": "当前浏览器的作品目录与本机账号不匹配，保留上次同步的数据。"}
            snapshot = {**result, "synced_at": int(time.time())}
            account = (snapshot.get("account") or {}) if platform == "xiaohongshu" else {}
            if account.get("id") and isinstance(account.get("followers"), int):
                key = f"xhs:followers:{profile}:{account['id']}"
                history = self._db.get(key) or []
                point = [snapshot["synced_at"], account["followers"]]
                if history and point[0] // 300 == history[-1][0] // 300:
                    history[-1] = point
                else:
                    history.append(point)
                snapshot["follower_history"] = history[-8640:]
                self._db.set(key, snapshot["follower_history"])
            self._db.set(_browser_snapshot_key(profile, platform), snapshot)
            if select:
                self._db.set(_PREFERRED_PROFILE, profile)
        return snapshot

    def _weixin_connection_path(self):
        return Path(self._data_dir()) / "weixin-connection.dpapi"


    def xhs_catalog(self, profile):
        return (self.browser_snapshot(profile, "xiaohongshu") or {}).get("items", [])

    def xhs_snapshot(self, profile, iid):
        return self._db.get(_xhs_comments_key(profile, iid)) or {}

    def xhs_discussions(self, profile):
        """Read one catalogue and its matching note snapshots before deriving audience statistics."""
        with self._db.transaction():
            archive = self.browser_snapshot(profile, "xiaohongshu") or {}
            snapshots = {note["id"]: self.xhs_snapshot(profile, note["id"]) for note in archive.get("items", [])}
        return archive, snapshots

    def _xhs_command(self, profile, action, iid, *extra):
        rows = platform_bridge.command([*platform_bridge.profile_args(profile), "tzfilm-xiaohongshu", action,
                                        "--id", iid, *extra, "-f", "json"], timeout=90,
                                       platform="xiaohongshu", write=action == "reply")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise platform_bridge.BridgeError(502, "小红书返回的数据无法核对。")
        return rows[0]

    def _run_xhs_sync(self, profile, incremental=False):
        state_key = f"xhs:sync:{profile}"
        state = {"done": 0, "errors": {}, "started": int(time.time())}
        try:
            archive = self.browser_snapshot(profile, "xiaohongshu") or {}
            if not archive or time.time() - archive.get("synced_at", 0) > 300:
                try:
                    archive = platform_bridge.read_archive("xiaohongshu", profile)
                    self._save_browser_snapshot(profile, "xiaohongshu", archive)
                except platform_bridge.BridgeError:
                    if not archive:
                        raise
                    state["catalog_cached"] = True
            works = archive["items"]
            state["total"] = len(works)
            self._db.set(state_key, state)
            # Zero comes from the creator's own note counters. Open each nonzero discussion to its end.
            pending = []
            counts = {w["id"]: str(w.get("comments") or "0") if w.get("comments") is not None else None for w in works}
            for w in works:
                if str(w.get("comments")) == "0" and not state.get("catalog_cached"):
                    self._db.set(_xhs_comments_key(profile, w["id"]), {"rows": [], "total": 0, "synced_at": int(time.time())})
                    state["done"] += 1
                elif incremental and not state.get("catalog_cached") and counts[w["id"]] is not None:
                    previous = self.xhs_snapshot(profile, w["id"])
                    if previous.get("catalog_count") == counts[w["id"]] and time.time() - previous.get("synced_at", 0) < 86400:
                        state["done"] += 1
                    else:
                        pending.append(w["id"])
                else:
                    pending.append(w["id"])
            self._db.set(state_key, state)
            for start in range(0, len(pending), 5):
                ids = pending[start:start + 5]
                args = [*platform_bridge.profile_args(profile), "tzfilm-xiaohongshu", "comments-group",
                        "--ids", ",".join(ids), "-f", "json"]
                batch = platform_bridge.command(args, timeout=260, platform="xiaohongshu")
                if not isinstance(batch, list):
                    raise ValueError("小红书返回的评论格式有误。")
                by_id = {d.get("id"): d for d in batch if isinstance(d, dict)}
                for iid in ids:
                    data = by_id.get(iid, {})
                    if data.get("error") or not isinstance(data.get("rows"), list):
                        state["errors"][iid] = data.get("error") or "这篇笔记未完成。"
                        continue
                    now = int(time.time())
                    previous = self.xhs_snapshot(profile, iid)
                    first_seen = {row["cid"]: row.get("first_seen", 0) for row in previous.get("rows", [])}
                    for row in data["rows"]:
                        row["first_seen"] = first_seen.get(row["cid"], now if previous else 0)
                    self._db.set(_xhs_comments_key(profile, iid), {**data, "synced_at": now, "catalog_count": None if state.get("catalog_cached") else counts[iid]})
                    state["done"] += 1
                self._db.set(state_key, state)
                if any("要求验证" in msg for msg in state["errors"].values()):
                    break
        except Exception as exc:
            state["error"] = str(exc)[:180]
        finally:
            state["finished"] = int(time.time())
            try:
                self._db.set(state_key, state)
            finally:
                self._sync_lock.release()

    def start_xhs_sync(self, body):
        profile = self.preferred_profile()
        if self._is_demo() or not profile:
            return 409, {"message": "请先在平台接入中选好已登录的浏览器。"}
        incremental = body.get("incremental") is True
        previous = self._db.get(f"xhs:sync:{profile}") or {}
        if incremental and time.time() - previous.get("finished", 0) < 240:
            return {"running": self._sync_lock.locked()}
        if self._sync_lock.acquire(blocking=False):
            try:
                self._db.set(f"xhs:sync:{profile}", {"done": 0, "started": int(time.time())})
                threading.Thread(target=self._run_xhs_sync, args=(profile, incremental), daemon=True).start()
            except BaseException:
                self._sync_lock.release()
                raise
        return {"running": True}

    def xhs_seen(self, profile):
        return self._db.get(f"xhs:seen:{profile}") or {}

    def mark_xhs_seen(self, body):
        profile, iid = self.preferred_profile(), body.get("item")
        if self._is_demo() or not profile or not any(w["id"] == iid for w in self.xhs_catalog(profile)):
            return 400, {"message": "请先选择当前账号的笔记。"}
        with self._db.transaction():
            seen = self.xhs_seen(profile)
            seen[iid] = self.xhs_snapshot(profile, iid).get("synced_at", 0)
            self._db.set(f"xhs:seen:{profile}", seen)
        return {"ok": True}

    def xhs_followups(self, profile):
        return self._db.get(f"xhs:follow:{profile}") or {}

    def follow_xhs(self, body):
        profile = self.preferred_profile()
        iid, cid = body.get("item"), body.get("cid")
        if self._is_demo() or not profile or not any(w["id"] == iid for w in self.xhs_catalog(profile)):
            return 400, {"message": "请先选择当前账号的笔记。"}
        if not any(row.get("cid") == cid for row in self.xhs_snapshot(profile, iid).get("rows", [])):
            return 404, {"message": "当前笔记里没有这条评论。"}
        with self._db.transaction():
            saved = self.xhs_followups(profile)
            if body.get("on") is True:
                saved[cid] = iid
            else:
                saved.pop(cid, None)
            self._db.set(f"xhs:follow:{profile}", saved)
        return {"ok": True}

    def xhs_comments(self, qs):
        if self._is_demo():
            return 409, {"message": "请在正式工作台里读取小红书笔记。"}
        profile = self.preferred_profile()
        iid = qs.get("item")
        notes, selected = [], {}
        for w in self.xhs_catalog(profile):
            data = self.xhs_snapshot(profile, w["id"])
            notes.append({"id": w["id"], "title": w["title"], "count": w.get("comments"),
                          "synced_at": data.get("synced_at"), "stored": len(data.get("rows", []))})
            if iid == w["id"]:
                selected = {"rows": [{k: v for k, v in row.items() if k != "uid"} for row in data.get("rows", [])],
                            "total": data.get("total")}
        if iid and not selected:
            return 404, {"message": "当前账号没有这条笔记。"}
        return {"notes": notes, **selected, "followups": self.xhs_followups(profile), "sync": self._db.get(f"xhs:sync:{profile}") or {}, "running": self._sync_lock.locked()}

    def reply_xhs(self, b):
        profile = self.preferred_profile()
        iid, cid, text = b.get("item"), b.get("cid"), b.get("text")
        check = b.get("check") is True
        if self._is_demo() or (not check and b.get("confirmed") is not True):
            return 400, {"message": "请先核对收件人并确认回复。"}
        if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 300 or "\x00" in text
                or not any(w["id"] == iid for w in self.xhs_catalog(profile))):
            return 400, {"message": "请核对笔记和回复内容。"}
        text = text.strip()
        rows = self.xhs_snapshot(profile, iid).get("rows", [])
        if not any(r["cid"] == cid and not r["is_me"] for r in rows):
            return 404, {"message": "没有找到可回复的原评论。"}
        with self._reply_lock:
            key = f"xhs:reply:{profile}:{iid}:{cid}:" + hashlib.sha256(text.encode()).hexdigest()
            previous = self._db.get(key)
            if not check and previous and time.time() - previous["ts"] < 86400:
                return 409, {"message": "这条回复已提交过，请先在小红书核对。"}
            if not check:
                self._db.set(key, {"status": "unknown", "ts": int(time.time())})
            try:
                result = self._xhs_command(profile, "reply-check" if check else "reply", iid, "--cid", cid, "--text=" + text)
            except platform_bridge.BridgeError as error:
                return error.status, error.payload()
            if check and result.get("status") == "ready":
                return {"status": "ready", "message": "已核对收件人、填入文字并取消。"}
            if not check and result.get("status") == "submitted":
                self._db.set(key, {"status": "submitted", "ts": int(time.time())})
                return {"status": "submitted", "message": "小红书已确认发送。同步评论后可以查看最新回复。"}
            return 502, {"message": "未拿到平台回执，请先到小红书核对。"}

    def _save_weixin_snapshot(self, appid, result):
        with self._db.transaction():
            snapshot = {**result, "synced_at": int(time.time())}
            if "overview" in result:
                snapshot["overview_at"] = snapshot["synced_at"]
            else:
                previous = self._db.get(_weixin_snapshot_key(appid)) or {}
                snapshot.update({k: previous[k] for k in ("overview", "overview_at") if k in previous})
            self._db.set(_weixin_snapshot_key(appid), snapshot)
        return snapshot

    def read(self, qs):
        if self._is_demo():
            return 409, {"message": "请在正式工作台里连接账号。"}
        try:
            platform = qs.get("platform")
            if platform == "weixin":
                credentials = weixin_drafts.connection(self._weixin_connection_path())
                draft = weixin_drafts.read_drafts(*credentials)
                if qs.get("overview") == "1":
                    draft["overview"] = weixin_drafts.account_overview(*credentials)
                return self._save_weixin_snapshot(credentials[0], draft)
            profile = qs.get("profile")
            result = platform_bridge.read_archive(platform, profile)
            if not profile:
                return result
            return self._save_browser_snapshot(profile, platform, result, select=True)
        except platform_bridge.BridgeError as error:
            return error.status, error.payload()

    def _update_douyin_works(self, items):
        # The catalogue may include drafts. Link it only if it overlaps the locally tracked account.
        own_ids = {row["item_id"] for row in self._db.query("SELECT item_id FROM works WHERE ord<999")}
        if own_ids and not any(item["aweme_id"] in own_ids for item in items):
            return False

        def published_at(item):
            return item.get("published_at") or int(item["aweme_id"]) >> 32

        ordered = sorted(items, key=published_at, reverse=True)
        # Keep historical comments and rank the current catalogue before them.
        self._db.execute("UPDATE works SET ord=?", (max(999, len(ordered)),))
        self._db.executemany(
            """INSERT INTO works(item_id,created,ord,source_title,total) VALUES(?,?,?,?,?)
               ON CONFLICT(item_id) DO UPDATE SET ord=excluded.ord,
               source_title=COALESCE(excluded.source_title,works.source_title),
               total=COALESCE(excluded.total,works.total)""",
            [(item["aweme_id"], published_at(item), index, item.get("title") or None, item.get("comment_count"))
             for index, item in enumerate(ordered)],
        )
        return True

    def status(self, _qs):
        if self._is_demo():
            return 409, {"message": "请在正式工作台里连接账号。"}
        try:
            return {**platform_bridge.profiles(), "preferred_profile": self.preferred_profile()}
        except platform_bridge.BridgeError as error:
            return error.status, error.payload()

    def snapshots(self, qs):
        if self._is_demo():
            return 409, {"message": "请在正式工作台里读取账号数据。"}
        profile = qs.get("profile") or self.preferred_profile()
        try:
            platform_bridge.profile_args(profile)
        except platform_bridge.BridgeError as error:
            return error.status, error.payload()
        snapshots = {}
        if profile:
            snapshots = {site: self.browser_snapshot(profile, site) for site in _BROWSER_PLATFORMS}
        try:
            appid, _ = weixin_drafts.connection(self._weixin_connection_path())
        except platform_bridge.BridgeError:
            return {"profile": profile, "snapshots": snapshots, "weixin_configured": False}
        snapshots["weixin"] = self._db.get(_weixin_snapshot_key(appid))
        return {"profile": profile, "snapshots": snapshots, "weixin_configured": True}

    def connect_weixin(self, data):
        if self._is_demo():
            return 409, {"message": "请在正式工作台里连接公众号。"}
        try:
            result = weixin_drafts.connect_and_read(self._weixin_connection_path(), data)
            return self._save_weixin_snapshot(data["appid"].strip(), result)
        except platform_bridge.BridgeError as error:
            return error.status, error.payload()
