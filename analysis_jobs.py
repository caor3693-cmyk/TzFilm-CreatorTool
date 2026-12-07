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
            if self._worker is None:
                self._recover_interrupted()
                self._start_worker()
            task_id = self._db.execute(
                "INSERT INTO an_tasks(kind, params, state, label, created) VALUES(?,?,?,?,?)",
                (kind, json.dumps(params, ensure_ascii=False), "queued", "排队中", int(time.time())),
            )
            task = self._make_task(task_id, kind, params)
            self._live[task_id] = task
            self._queue.put(task)
            return task.public()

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
        with self._lock:
            task.state, task.label = state, label
            task.save(finished=int(time.time()), **extra)
            self._live.pop(task.id, None)

    def _complete(self, task, report):
        title, key, blocks, videos = report
        now = int(time.time())
        with self._db.transaction():
            report_id = self._db.execute(
                """INSERT INTO an_reports(kind, key, title, ts, params, data, cli_calls, ai_calls, prompt_tokens,
                   completion_tokens, cost, models) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (task.kind, key, title, now, json.dumps(task.params, ensure_ascii=False),
                 json.dumps({"blocks": blocks, "videos": videos}, ensure_ascii=False), task.cli_calls, task.ai_calls,
                 task.pt, task.ct, None if task.unpriced else round(task.cost, 5), "、".join(sorted(task.models))),
            )
            self._db.execute(
                """DELETE FROM an_reports WHERE id IN (
                   SELECT id FROM an_reports WHERE kind=? AND key=? ORDER BY ts DESC, id DESC LIMIT -1 OFFSET 20)""",
                (task.kind, key),
            )
            task.state, task.step, task.label = "done", task.steps, "完成"
            task.save(report_id=report_id, finished=now)
