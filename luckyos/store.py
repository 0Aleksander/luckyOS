"""Every save goes to a local queue first; the vault gets it in one commit after a quiet minute.

Why: a commit per tick would flood the vault history, and writing notes only inside sync()
(after getting up to date) means a bot editing the same note can't cause a conflict.
The queue is a JSON file, so it survives a crash, and it's kept until the push succeeds.

Locks: self.lock guards the queue in memory and is only ever held for a moment, so ticks and journal
edits are accepted even while git runs. self.flush_lock covers one whole flush (snapshot → write + git →
reconcile): two overlapping flushes can't write out of order, so an older journal can't overwrite a newer one.
"""
import json
import sys
import threading
import time
from datetime import date
from pathlib import Path

from . import config as C, pipeline as PL, tasks as T, vault as V
from .fsutil import atomic_write, read


class Store:
    def __init__(self, vault: Path, state_file: Path, sync=None, delay: float = 60):
        self.vault, self.state_file, self.sync, self.delay = Path(vault).resolve(), state_file, sync, delay
        self.lock = threading.RLock()
        self.flush_lock = threading.Lock()
        self.timer = None
        self.last = None   # result of the last flush
        self.days, self.oneoffs, self.tasks = {}, {}, {}
        self.adds = {}   # json [note, heading, text] -> date added; written before the ticks
        self.pipes = {}  # seq (str, sortable) -> [note, op]: pipeline changes, applied in order after the ticks
        if state_file.exists():
            try:
                s = json.loads(state_file.read_text())
                self.days = {k: V.normalise(r) for k, r in (s.get("days") or {}).items()}
                self.oneoffs = s.get("oneoffs") or {}
                self.tasks = {self._tkey(t[0], t[1], t[2]): [bool(t[3]), t[4]] for t in s.get("tasks") or []}
                self.adds = {json.dumps(a[:3], ensure_ascii=False): a[3] for a in s.get("adds") or []}
                self.pipes = {str(q[0]): [q[1], PL.check(q[2])] for q in s.get("pipes") or []}
            except (ValueError, AttributeError, UnicodeDecodeError, TypeError, IndexError) as e:
                bad = state_file.with_name(f"{state_file.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
                state_file.rename(bad)   # keep it for a human, never drop it
                print(f"luckyOS: queue file was unreadable ({e}), kept as {bad}", file=sys.stderr, flush=True)

    @staticmethod
    def _tkey(rel: str, n: int, text: str) -> str:
        return json.dumps([rel, int(n), text], ensure_ascii=False)

    # ---- reads (the queue wins over the vault) ----
    def cfg(self) -> dict:
        cfg = C.load(self.vault)
        with self.lock:
            q = dict(self.oneoffs)
        for o in cfg["oneoffs"]:
            if o["label"] in q:
                done, d = q[o["label"]]
                o["done"], o["date"] = done, d if done else None
        return cfg

    def records(self, a: date, b: date) -> dict:
        r = V.records(self.vault, a, b)
        with self.lock:
            for k, rec in self.days.items():
                if a.isoformat() <= k <= b.isoformat():
                    r[k] = rec
        return r

    def day(self, d: date) -> dict:
        with self.lock:
            q = self.days.get(d.isoformat())
        return q or V.read_day(self.vault, d) or {"done": {}, "note": "", "routine": None}

    def overlay(self, rel: str, text: str) -> str:
        """A note's text with its queued task ticks applied, so the page sees them before they're written."""
        with self.lock:
            mine = [(json.loads(k), v) for k, v in self.tasks.items() if json.loads(k)[0] == rel]
            adds = [json.loads(k) for k in self.adds if json.loads(k)[0] == rel]
            ops = [op for _, (r, op) in sorted(self.pipes.items()) if r == rel]
        return PL.apply_all(self._apply(text, mine, adds), ops)

    @staticmethod
    def _apply(text: str, items, adds=()) -> str:
        for _, heading, body in adds:   # new tasks first: the ticks' numbers were counted with them in
            try:
                text = T.add_task(text, heading, body)
            except T.NoSection:
                text = T.add_task(text, "", body)   # heading renamed meanwhile: keep the task, at the end
        for (rel, n, want), (done, d) in items:
            try:
                text = T.set_task(text, n, want, done, date.fromisoformat(d))
            except T.TaskMoved:
                pass   # edited away meanwhile: the note wins
        return text

    def _log_ticks(self, ticked) -> list:
        """One line in that day's daily note per task ticked from the page (once: a rerun writes nothing new)."""
        out = []
        by_day = {}
        for rel, text, d in ticked:
            by_day.setdefault(d, []).append((rel, text))
        for d, items in sorted(by_day.items()):
            p = V.daily_path(self.vault, date.fromisoformat(d))
            t, nl = read(p) if p.is_file() else (f"# {d}\n", "\n")
            new = t
            for rel, text in items:
                plain = " ".join(text.replace("**", "").split())
                line = f"- Done: {plain} ([[{Path(rel).stem}]], ticked in luckyOS)"
                if line not in new:
                    new = new.rstrip("\n") + "\n" + line + "\n"
            if new != t:
                p.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(p, new, nl)
            out.append(p)
        return out

    def pending(self) -> int:
        with self.lock:
            return len(self.days) + len(self.oneoffs) + len(self.tasks) + len(self.adds) + len(self.pipes)

    # ---- writes ----
    def put_day(self, d: date, rec: dict):
        with self.lock:
            self.days[d.isoformat()] = rec
            self._changed()

    def merge_day(self, d: date, patch: dict) -> dict:
        """Apply only what changed onto the day as it stands (queue, else the vault)."""
        with self.lock:
            base = self.days.get(d.isoformat()) or V.read_day(self.vault, d) or {"done": {}, "note": "", "routine": None}
            done = dict(base["done"])
            for k, v in (patch.get("done") or {}).items():
                if v:
                    done[k] = v
                else:
                    done.pop(k, None)
            rec = {"done": done, "note": patch.get("note", base["note"]),
                   "routine": patch["routine"] if "routine" in patch else base["routine"]}
            self.days[d.isoformat()] = rec
            self._changed()
            return rec

    def put_oneoff(self, label: str, done: bool, d: date):
        if label not in [o["label"] for o in C.load(self.vault)["oneoffs"]]:
            raise C.UnknownOneOff(label)
        with self.lock:
            self.oneoffs[label] = [done, d.isoformat()]
            self._changed()

    def put_task(self, rel: str, n: int, text: str, done: bool, d: date):
        with self.lock:
            self.tasks[self._tkey(rel, n, text)] = [done, d.isoformat()]
            self._changed()

    def add_task(self, rel: str, heading: str, text: str, d: date):
        with self.lock:
            self.adds[json.dumps([rel, heading, text], ensure_ascii=False)] = d.isoformat()
            self._changed()

    def add_pipe(self, rel: str, ops: list):
        """Pipeline changes for one note, kept in the order they were made."""
        with self.lock:
            base = time.time_ns()
            for i, op in enumerate(ops):
                self.pipes[f"{base:020d}-{i:03d}"] = [rel, op]
            self._changed()

    def _changed(self, delay=None):
        self._save()
        self._schedule(self.delay if delay is None else delay)

    def _schedule(self, delay):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self.timer = threading.Timer(delay, self.flush)
            self.timer.daemon = True
            self.timer.start()

    def _save(self):
        with self.lock:
            s = {"days": self.days, "oneoffs": self.oneoffs,
                 "tasks": [[*json.loads(k), *v] for k, v in self.tasks.items()],
                 "adds": [[*json.loads(k), v] for k, v in self.adds.items()],
                 "pipes": [[k, *v] for k, v in self.pipes.items()]}
            atomic_write(self.state_file, json.dumps(s, ensure_ascii=False))

    # ---- flush: snapshot (locked) → write + git (unlocked) → reconcile (locked) ----
    def flush(self) -> dict:
        with self.flush_lock:
            return self._flush()

    def _flush(self) -> dict:
        with self.lock:
            if self.timer:
                self.timer.cancel(); self.timer = None
            if not (self.days or self.oneoffs or self.tasks or self.adds or self.pipes):
                return self.last or {"pushed": True, "committed": False, "error": None}
            days, oneoffs, tasks, adds, pipes = dict(self.days), dict(self.oneoffs), dict(self.tasks), dict(self.adds), dict(self.pipes)
        by_note, adds_by = {}, {}
        tasks_list = [(json.loads(k), v) for k, v in tasks.items()]
        for k, v in tasks.items():
            key = json.loads(k)
            by_note.setdefault(key[0], []).append((key, v))
        for k in adds:
            key = json.loads(k)
            adds_by.setdefault(key[0], []).append(key)
            by_note.setdefault(key[0], [])
        pipes_by = {}
        for k, (rel, op) in sorted(pipes.items()):
            pipes_by.setdefault(rel, []).append(op)
            by_note.setdefault(rel, [])

        def write():
            paths = []
            if days:
                cfg = C.load(self.vault)
                paths += [V.write_day(self.vault, cfg, date.fromisoformat(k), rec) for k, rec in sorted(days.items())]
            if oneoffs:
                p = self.vault / C.HABITS_NOTE
                t, nl = read(p)
                for label, (done, d) in oneoffs.items():
                    try:
                        t = C.set_oneoff(t, label, done, date.fromisoformat(d))
                    except KeyError:
                        pass   # renamed in the note meanwhile: the note wins
                atomic_write(p, t, nl)
                paths.append(p)
            for rel, items in by_note.items():
                p = self.vault / rel
                if not p.is_file():
                    continue
                t, nl = read(p)
                new = PL.apply_all(self._apply(t, items, adds_by.get(rel, ())), pipes_by.get(rel, ()))
                if new != t:
                    atomic_write(p, new, nl)
                paths.append(p)
            ticked = [(key[0], key[2], d) for key, (done, d) in tasks_list if done]
            if ticked:
                paths += self._log_ticks(ticked)
            return paths

        parts = ([max(days)] if days else []) + (["one-offs"] if oneoffs else []) + [Path(r).stem for r in by_note]
        msg = ("Lock-in " if days or oneoffs else "luckyOS: tasks in " if adds else "luckyOS: ticks in " if tasks else "luckyOS: pipeline in ") + ", ".join(parts[:3]) + (" …" if len(parts) > 3 else "")
        targets = [V.daily_path(self.vault, date.fromisoformat(k)) for k in days] + \
                  sorted({V.daily_path(self.vault, date.fromisoformat(v[1])) for v in tasks.values() if v[0]}) + \
                  ([self.vault / C.HABITS_NOTE] if oneoffs else []) + [self.vault / r for r in by_note]
        try:
            if self.sync:
                res = self.sync(self.vault, write, msg, targets)
            else:
                write(); res = {"committed": False, "pushed": False, "error": "git off"}
        except Exception as e:  # keep the queue, try again later
            self.last = {"committed": False, "pushed": False, "stage": "write", "error": f"{type(e).__name__}: {e}"}
            self._schedule(max(self.delay * 5, 30))
            return self.last
        self.last = res
        if self.sync and not res.get("pushed"):
            # not on the remote yet: keep it queued. write() is idempotent, so the next sync simply
            # writes it again, even if a bot's commit forced us to drop our unpushed one.
            self._schedule(max(self.delay * 5, 30))
            return res
        with self.lock:   # on the remote (or git is off and it's written): drop what we flushed, keep newer edits
            for q, snap in ((self.days, days), (self.oneoffs, oneoffs), (self.tasks, tasks), (self.adds, adds), (self.pipes, pipes)):
                for k, v in snap.items():
                    if q.get(k) == v:
                        del q[k]
            self._save()
        return res
