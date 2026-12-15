"""Own the selected browser, creator catalogues, and account-scoped snapshots."""

import hashlib
import threading
import time
from pathlib import Path

from input_values import compact_count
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
    def __init__(self, db, data_dir, is_demo, on_catalogue=None):
        self._db = db
        self._on_catalogue = on_catalogue
        self._data_dir = data_dir
        self._is_demo = is_demo
        self._sync_lock = threading.Lock()
        self._reply_lock = threading.Lock()

    def set_catalogue_callback(self, callback):
        self._on_catalogue = callback

    def preferred_profile(self, platform="douyin"):
        if not self._db.ready or self._is_demo():
            return None
        # Old databases shared one browser. Retain it until each platform has its own selection.
        return self._db.get(f"opencli:selected:{platform}") or self._db.get(_PREFERRED_PROFILE)

    def douyin_owner(self):
        return self._db.get("opencli:douyin_owner") if self._db.ready else None

    def browser_snapshot(self, profile, platform):
        return self._db.get(_browser_snapshot_key(profile, platform)) if profile else None

    def _save_browser_snapshot(self, profile, platform, result, *, select=False):
        with self._db.transaction():
            if platform == "douyin" and select:
                owner = self.douyin_owner()
                incoming = result.get("owner")
                if ((owner and incoming != owner) or not self._update_douyin_works(result["items"])):
                    return 409, {"message": "当前浏览器的作品目录与本机账号不匹配，保留上次同步的数据。"}
                if incoming:
                    self._db.set("opencli:douyin_owner", incoming)
            snapshot = {**result, "synced_at": int(time.time())}
            account = (snapshot.get("account") or {}) if platform == "xiaohongshu" else {}
            if platform == "xiaohongshu":
                old = self.browser_snapshot(profile, platform) or {}
                previous_id = (old.get("account") or {}).get("id")
                if previous_id and account.get("id") != previous_id:
                    return 409, {"message": "小红书账号变更或身份未确认，已保留原数据。请核对登录账号或改用独立浏览器。"}
                notes = {row["id"]: row for row in old.get("items", [])}
                for note in snapshot.get("items", []):
                    previous = notes.get(note["id"], {})
                    history = list(previous.get("comment_history", []))
                    current = compact_count(note.get("comments"))
                    pending_zero = current == 0 and self.xhs_snapshot(profile, note["id"]).get("rows")
                    if current is not None and not pending_zero:
                        point = [snapshot["synced_at"], current]
                        if history and history[-1][0] // 300 == point[0] // 300:
                            history[-1] = point
                        else:
                            history.append(point)
                    note["comment_history"] = history[-576:]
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
                self._db.set(f"opencli:selected:{platform}", profile)
                if platform == "douyin" and self._on_catalogue:
                    self._on_catalogue(profile, snapshot)
        return snapshot

    def _weixin_connection_path(self):
        return Path(self._data_dir()) / "weixin-connection.dpapi"


    def xhs_catalog(self, profile):
        return (self.browser_snapshot(profile, "xiaohongshu") or {}).get("items", [])

    def xhs_snapshot(self, profile, iid):
        return self._db.get(_xhs_comments_key(profile, iid)) or {}

    def label_xhs(self, body):
        profile, iid, label = self.preferred_profile("xiaohongshu"), body.get("item"), body.get("label")
        if body.get("profile", profile) != profile:
            return 409, {"message": "小红书账号已切换，请刷新后再改名。"}
        if not profile or not isinstance(label, str) or len(label) > 40 or not any(w["id"] == iid for w in self.xhs_catalog(profile)):
            return 400, {"message": "请核对笔记与名称。"}
        with self._db.transaction():
            labels = self._db.get(f"xhs:labels:{profile}") or {}
            labels[iid] = label.strip()
            self._db.set(f"xhs:labels:{profile}", labels)
        return {"ok": True}

    def xhs_activity(self, profile):
        return {"sync": self._db.get(f"xhs:sync:{profile}") or {}, "running": self._sync_lock.locked(),
                "sent": self._db.get(f"xhs:outbox:{profile}") or []}

    def xhs_discussions(self, profile):
        """Read one catalogue and its matching note snapshots before deriving audience statistics."""
        with self._db.transaction():
            archive = self.browser_snapshot(profile, "xiaohongshu") or {}
            labels = self._db.get(f"xhs:labels:{profile}") or {}
            for note in archive.get("items", []):
                note["label"] = labels.get(note["id"], "")
            snapshots = {note["id"]: self.xhs_snapshot(profile, note["id"]) for note in archive.get("items", [])}
        return archive, snapshots

    def _xhs_command(self, profile, action, iid, *extra):
        rows = platform_bridge.command([*platform_bridge.profile_args(profile), "tzfilm-xiaohongshu", action,
                                        "--id", iid, *extra, "-f", "json"], timeout=90,
                                       platform="xiaohongshu", write=action == "reply")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise platform_bridge.BridgeError(502, "小红书返回的数据无法核对。")
        return rows[0]

    def _run_xhs_sync(self, profile, incremental=False, item=None):
        state_key = f"xhs:sync:{profile}"
        state = {"done": 0, "errors": {}, "started": int(time.time())}
        try:
            archive = self.browser_snapshot(profile, "xiaohongshu") or {}
            if not archive or time.time() - archive.get("synced_at", 0) > 300:
                try:
                    archive = platform_bridge.read_archive("xiaohongshu", profile)
                    saved = self._save_browser_snapshot(profile, "xiaohongshu", archive)
                    if isinstance(saved, tuple):
                        state["error"] = saved[1]["message"]
                        return
                    archive = saved
                except platform_bridge.BridgeError:
                    if not archive:
                        raise
                    state["catalog_cached"] = True
            works = [w for w in archive["items"] if not w.get("scheduled") and (not item or w["id"] == item)]
            if item and not works:
                state["error"] = "笔记尚未发布或不在当前目录，请刷新后核对。"
                return
            state["total"] = len(works)
            self._db.set(state_key, state)
            # A falling counter is not evidence of deletion. Check the discussion before replacing saved rows.
            pending = []
            counts = {w["id"]: str(w.get("comments") or "0") if w.get("comments") is not None else None for w in works}
            for w in works:
                previous = self.xhs_snapshot(profile, w["id"])
                if counts[w["id"]] == "0" and not state.get("catalog_cached"):
                    if previous.get("rows") or previous.get("total"):
                        pending.append(w["id"])
                        continue
                    if not incremental or not previous or time.time() - previous.get("synced_at", 0) >= 86400:
                        self._db.set(_xhs_comments_key(profile, w["id"]),
                                     {"rows": [], "total": 0, "catalog_count": "0", "synced_at": int(time.time())})
                    state["done"] += 1
                elif incremental and not state.get("catalog_cached") and counts[w["id"]] is not None:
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
                    owner = (archive.get("account") or {}).get("id")
                    if (isinstance(owner, str) and len(owner) == 24 and data.get("owner")
                            and data["owner"] != owner):
                        state["errors"][iid] = "笔记作者与目录账号不一致，已保留上次评论。"
                        continue
                    if not data["rows"] and previous.get("rows") and (
                            data.get("total") != 0 or counts[iid] != "0" or state.get("catalog_cached")):
                        state["errors"][iid] = "目录与评论详情未同时确认清零，已保留上次评论。"
                        continue
                    first_seen = {row["cid"]: row.get("first_seen", 0) for row in previous.get("rows", [])}
                    for row in data["rows"]:
                        row["first_seen"] = first_seen.get(row["cid"], now if previous else 0)
                    mismatch = counts[iid] == "0" and data["rows"]
                    count = None if state.get("catalog_cached") or mismatch else counts[iid]
                    self._db.set(_xhs_comments_key(profile, iid), {**data, "synced_at": now, "catalog_count": count})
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
        profile = self.preferred_profile("xiaohongshu")
        if self._is_demo() or not profile:
            return 409, {"message": "请先在平台接入中选好已登录的浏览器。"}
        item = body.get("item")
        if body.get("profile", profile) != profile:
            return 409, {"message": "小红书账号已切换，请刷新后再同步。"}
        if item and not any(w["id"] == item and not w.get("scheduled") for w in self.xhs_catalog(profile)):
            return 400, {"message": "当前账号没有这篇笔记。"}
        incremental = body.get("incremental") is True
        previous = self._db.get(f"xhs:sync:{profile}") or {}
        if incremental and not body.get("manual") and time.time() - previous.get("finished", 0) < 240:
            return {"running": self._sync_lock.locked(), "started": False, "message": "刚刚同步过评论。"}
        if not self._sync_lock.acquire(blocking=False):
            return {"running": True, "started": False, "message": "已有评论同步任务，本次没有排队，请在结束后再试。"}
        try:
            self._db.set(f"xhs:sync:{profile}", {"done": 0, "started": int(time.time())})
            threading.Thread(target=self._run_xhs_sync, args=(profile, incremental, item), daemon=True).start()
        except BaseException:
            self._sync_lock.release()
            raise
        return {"running": True, "started": True}

    def xhs_seen(self, profile):
        return self._db.get(f"xhs:seen:{profile}") or {}

    def mark_xhs_seen(self, body):
        profile, iid = self.preferred_profile("xiaohongshu"), body.get("item")
        if body.get("profile", profile) != profile:
            return 409, {"message": "小红书账号已切换，请先刷新页面。"}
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
        profile = self.preferred_profile("xiaohongshu")
        iid, cid = body.get("item"), body.get("cid")
        if body.get("profile", profile) != profile:
            return 409, {"message": "小红书账号已切换，请先刷新页面。"}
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
        profile = self.preferred_profile("xiaohongshu")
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
        profile = self.preferred_profile("xiaohongshu")
        iid, cid, text = b.get("item"), b.get("cid"), b.get("text")
        if b.get("profile", profile) != profile:
            return 409, {"message": "小红书账号已切换，请刷新后重新核对收件人。"}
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
                with self._db.transaction():
                    ts = int(time.time())
                    self._db.set(key, {"status": "submitted", "ts": ts})
                    original = next(r for r in rows if r["cid"] == cid)
                    outbox = self._db.get(f"xhs:outbox:{profile}") or []
                    outbox.insert(0, {"item_id":iid, "nick":original.get("nick"), "parent":original.get("text", ""),
                                      "text":text, "status":"submitted", "ts":ts})
                    self._db.set(f"xhs:outbox:{profile}", outbox[:100])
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
            """INSERT INTO works(item_id,created,ord,source_title,total,published_at,publication_state)
               VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(item_id) DO UPDATE SET ord=excluded.ord,
               published_at=COALESCE(excluded.published_at,works.published_at),
               publication_state=excluded.publication_state,
               source_title=COALESCE(excluded.source_title,works.source_title),
               total=COALESCE(excluded.total,works.total)""",
            [(item["aweme_id"], item.get("created_at") or published_at(item), index, item.get("title") or None,
              item.get("comment_count"), item.get("published_at"), item.get("status"))
             for index, item in enumerate(ordered)],
        )
        return True

    def status(self, _qs):
        if self._is_demo():
            return 409, {"message": "请在正式工作台里连接账号。"}
        try:
            return {**platform_bridge.profiles(), "preferred_profile": self.preferred_profile() or self.preferred_profile("xiaohongshu")}
        except platform_bridge.BridgeError as error:
            return error.status, error.payload()

    def snapshots(self, qs):
        if self._is_demo():
            return 409, {"message": "请在正式工作台里读取账号数据。"}
        chosen = qs.get("profile")
        profiles = {site: chosen or self.preferred_profile(site) for site in _BROWSER_PLATFORMS}
        profile = profiles["douyin"] or profiles["xiaohongshu"]
        try:
            for selected in profiles.values():
                platform_bridge.profile_args(selected)
        except platform_bridge.BridgeError as error:
            return error.status, error.payload()
        snapshots = {site: self.browser_snapshot(selected, site) for site, selected in profiles.items() if selected}
        try:
            appid, _ = weixin_drafts.connection(self._weixin_connection_path())
        except platform_bridge.BridgeError:
            return {"profile": profile, "profiles": profiles, "snapshots": snapshots, "weixin_configured": False}
        snapshots["weixin"] = self._db.get(_weixin_snapshot_key(appid))
        return {"profile": profile, "profiles": profiles, "snapshots": snapshots, "weixin_configured": True}

    def connect_weixin(self, data):
        if self._is_demo():
            return 409, {"message": "请在正式工作台里连接公众号。"}
        try:
            result = weixin_drafts.connect_and_read(self._weixin_connection_path(), data)
            return self._save_weixin_snapshot(data["appid"].strip(), result)
        except platform_bridge.BridgeError as error:
            return error.status, error.payload()
