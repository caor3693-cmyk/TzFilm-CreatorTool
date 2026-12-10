"""In-process queue and durable state for the four report workflows."""

import json
import threading
import time
from queue import Queue


class Cancelled(Exception):
    pass


class AnalysisJobs:
    """Run one report at a time and own its admission, cancellation, and final commit."""

    def __init__(self, db, kind_names, make_task, run_report, log_failure):
        self._db = db
        self._kind_names = kind_names
        self._make_task = make_task
        self._run_report = run_report
        self._log_failure = log_failure
        self._lock = threading.Lock()
        self._queue = Queue()
        self._live = {}
        self._worker = None

    def start(self):
        """Mark tasks from before the current process as interrupted."""
        with self._lock:
            self._recover_interrupted()
            self._start_worker()

    def submit(self, kind, params, *, limit=None, one_per_kind=False):
        with self._lock:
            if limit is not None and len(self._live) >= limit:
                return None
            if one_per_kind and any(task.kind == kind for task in self._live.values()):
                return None
            resume_id = params.get("resume_id")
            if resume_id:
                if any(task.report_id == resume_id for task in self._live.values()):
                    return None
                if not self._db.one("SELECT 1 FROM an_reports WHERE id=? AND radar_input IS NOT NULL AND ai_calls=?",
                                    (resume_id, params["expected_calls"])):
                    return None
            if self._worker is None:
                self._recover_interrupted()
                self._start_worker()
            task_id = self._db.execute(
                "INSERT INTO an_tasks(kind, params, state, label, created, report_id) VALUES(?,?,?,?,?,?)",
                (kind, json.dumps(params, ensure_ascii=False), "queued", "排队中", int(time.time()), resume_id),
            )
            task = self._make_task(task_id, kind, params)
            self._live[task_id] = task
            self._queue.put(task)
            return task.public()

    def delete_report(self, report_id):
        with self._lock:
            if any(task.report_id == report_id for task in self._live.values()):
                return False
            self._db.execute("DELETE FROM an_reports WHERE id=?", (report_id,))
            return True

    def checkpoint(self, task, report, snapshot):
        """Publish the source material before starting the fallible final call."""
        with self._lock, self._db.transaction():
            if task.cancel:
                raise Cancelled()
            report_id = self.insert_report(task, report, "partial", json.dumps(snapshot, ensure_ascii=False))
            task.save(report_id=report_id)
            task.report_id = report_id

    def cancel(self, task_id):
        with self._lock:
            task = self._live.get(task_id)
            if task is None:
                return False
            task.cancel = True
            return True

    def live(self):
        with self._lock:
            return [task.public() for task in self._live.values()]

    def status(self):
        with self._lock:
            live = [task.public() for task in self._live.values()]
            rows = self._db.query(
                "SELECT * FROM an_tasks WHERE state NOT IN ('queued','running') ORDER BY id DESC LIMIT 8"
            )
        recent = []
        for row in rows:
            task = dict(row)
            task["kind_name"] = self._kind_names.get(task["kind"], task["kind"])
            task["params"] = json.loads(task["params"] or "{}")
            recent.append(task)
        return {"live": live, "recent": recent}

    def _recover_interrupted(self):
        active = list(self._live) or [-1]
        placeholders = ",".join("?" for _ in active)
        self._db.execute(
            "UPDATE an_tasks SET state='partial', label='样本已保存，汇总待补', err='汇总时看板重启了', finished=? "
            "WHERE state IN ('queued','running') AND report_id IN (SELECT id FROM an_reports WHERE radar_input IS NOT NULL) "
            f"AND id NOT IN ({placeholders})", [int(time.time()), *active]
        )
        self._db.execute(
            "UPDATE an_tasks SET state='error', err='看板重启了，这次没跑完' "
            f"WHERE state IN ('queued','running') AND id NOT IN ({placeholders})", active
        )

    def _start_worker(self):
        if self._worker is None:
            worker = threading.Thread(target=self._consume, name="analysis-reports", daemon=True)
            worker.start()
            self._worker = worker

    def _consume(self):
        while True:
            task = self._queue.get()
            try:
                self._process(task)
            except Exception as error:
                # Even if writing the failure status fails, later tasks still get a worker.
                self._log_failure(task.kind, error)
            finally:
                with self._lock:
                    self._live.pop(task.id, None)
                self._queue.task_done()

    def _process(self, task):
        try:
            if task.cancel:
                raise Cancelled()
            task.state = "running"
            task.save(started=int(time.time()))
            report = self._run_report(task)
            with self._lock:
                if task.cancel:
                    raise Cancelled()
                self._complete(task, report)
                self._live.pop(task.id, None)
        except Cancelled:
            self._finish(task, "cancelled", "已取消")
        except Exception as error:
            if not isinstance(error, RuntimeError):
                self._log_failure(task.kind, error)
            self._finish(task, "error", "出错了", err=str(error)[:300] or type(error).__name__)

    def _finish(self, task, state, label, **extra):
        with self._lock, self._db.transaction():
            if task.report_id and not task.params.get("resume_id") and state == "cancelled":
                self._db.execute("DELETE FROM an_reports WHERE id=?", (task.report_id,))
                extra["report_id"] = None
            elif task.report_id and (task.prior_usage or not task.params.get("resume_id")):
                self._save_usage(task)
                if state == "error":
                    state, label = "partial", "样本已保存，汇总待补"
            task.state, task.label = state, label
            task.save(finished=int(time.time()), **extra)
            self._live.pop(task.id, None)

    def insert_report(self, task, report, summary_state="", snapshot=None, *, ts=None):
        """Store the same report format for queued tasks, radar checkpoints and historical demo samples."""
        title, key, blocks, videos = report
        return self._db.execute(
            """INSERT INTO an_reports(kind, key, title, ts, params, data, cli_calls, ai_calls, prompt_tokens,
               completion_tokens, cost, models, summary_state, radar_input) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (task.kind, key, title, int(time.time()) if ts is None else ts, json.dumps(task.params, ensure_ascii=False),
             json.dumps({"blocks": blocks, "videos": videos}, ensure_ascii=False), task.cli_calls, task.ai_calls,
             task.pt, task.ct, None if task.unpriced else round(task.cost, 5), "、".join(sorted(task.models)),
             summary_state, snapshot),
        )

    def record_summary_usage(self, task, usage):
        with self._db.transaction():
            task.save(summary_usage=json.dumps(usage))
            if task.report_id:
                self._save_usage(task)

    def _save_usage(self, task):
        # A task shows the incremental cost. Its report includes all previous attempts.
        old = task.prior_usage
        cost = None if task.unpriced or old.get("cost", 0) is None else round(old.get("cost", 0) + task.cost, 5)
        models = task.models.union(filter(None, (old.get("models") or "").split("、")))
        self._db.execute(
            "UPDATE an_reports SET cli_calls=?, ai_calls=?, prompt_tokens=?, completion_tokens=?, cost=?, models=? WHERE id=?",
            (old.get("cli_calls", 0) + task.cli_calls, old.get("ai_calls", 0) + task.ai_calls,
             old.get("prompt_tokens", 0) + task.pt, old.get("completion_tokens", 0) + task.ct,
             cost, "、".join(sorted(models)), task.report_id),
        )

    def _complete(self, task, report):
        title, key, blocks, videos = report
        with self._db.transaction():
            if task.report_id:
                report_id = task.report_id
                state = "partial" if task.summary_error else "complete"
                self._db.execute(
                    """UPDATE an_reports SET data=?, summary_state=?,
                       radar_input=CASE WHEN ?='partial' THEN radar_input ELSE NULL END WHERE id=?""",
                    (json.dumps({"blocks": blocks, "videos": videos}, ensure_ascii=False), state, state, report_id),
                )
                self._save_usage(task)
            else:
                report_id = self.insert_report(task, report)
            # Keep reports currently in use and the most recent completed comparison baseline.
            keep = {t.report_id for t in self._live.values() if t.report_id}
            keep.add(report_id)
            placeholders = ",".join("?" for _ in keep)
            self._db.execute(
                f"""DELETE FROM an_reports WHERE id IN (
                   SELECT id FROM an_reports WHERE kind=? AND key=? ORDER BY (id IN ({placeholders})) DESC,
                   (id=COALESCE((SELECT id FROM an_reports WHERE kind=? AND key=? AND summary_state='complete'
                                 ORDER BY ts DESC, id DESC LIMIT 1),-1)) DESC, ts DESC, id DESC LIMIT -1 OFFSET 20)""",
                (task.kind, key, *keep, task.kind, key),
            )
            task.state = "partial" if task.summary_error else "done"
            task.step = task.steps
            task.label = "样本已保存，汇总待补" if task.summary_error else "完成"
            task.save(report_id=report_id, finished=int(time.time()), err=task.summary_error or None)
