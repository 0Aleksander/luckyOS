"""Ticks save instantly to a local queue; the vault gets them in one commit after a quiet minute.

Why: a commit per tick would flood the vault history, and writing the note only
inside sync() (after a pull) means a bot editing the same daily note can't cause
a conflict. The queue survives a crash because it's kept in a JSON file.
"""
import json
import sys
import threading
import time
from datetime import date
from pathlib import Path

from . import config as C, vault as V
from .fsutil import atomic_write, read


class Store:
    def __init__(self, vault: Path, state_file: Path, sync=None, delay: float = 60):
        self.vault, self.state_file, self.sync, self.delay = vault, state_file, sync, delay
        self.lock = threading.RLock()
        self.timer = None
        self.last = None   # result of the last flush
        self.days, self.oneoffs = {}, {}
        if state_file.exists():
            try:
                s = json.loads(state_file.read_text())
                self.days = {k: V.normalise(r) for k, r in (s.get("days") or {}).items()}
                self.oneoffs = s.get("oneoffs") or {}
            except (ValueError, AttributeError, UnicodeDecodeError) as e:   # keep it for a human, never drop it
                bad = state_file.with_name(f"{state_file.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
                state_file.rename(bad)
                print(f"luckyOS: queue file was unreadable ({e}), kept as {bad}", file=sys.stderr, flush=True)

    # ---- reads (queue wins over the vault) ----
    def cfg(self) -> dict:
        cfg = C.load(self.vault)
        for o in cfg["oneoffs"]:
            if o["label"] in self.oneoffs:
                done, d = self.oneoffs[o["label"]]
                o["done"], o["date"] = done, d if done else None
        return cfg

    def records(self, a: date, b: date) -> dict:
        with self.lock:
            r = V.records(self.vault, a, b)
            for k, rec in self.days.items():
                if a.isoformat() <= k <= b.isoformat():
                    r[k] = rec
            return r

    def day(self, d: date) -> dict:
        with self.lock:
            return self.days.get(d.isoformat()) or V.read_day(self.vault, d) or {"done": {}, "note": "", "routine": None}

    def pending(self) -> int:
        return len(self.days) + len(self.oneoffs)

    # ---- writes ----
    def put_day(self, d: date, rec: dict):
        with self.lock:
            self.days[d.isoformat()] = rec
            self._changed()

    def put_oneoff(self, label: str, done: bool, d: date):
        with self.lock:
            if label not in [o["label"] for o in C.load(self.vault)["oneoffs"]]:
                raise C.UnknownOneOff(label)
            self.oneoffs[label] = [done, d.isoformat()]
            self._changed()

    def _changed(self, delay=None):
        self._save()
        self._schedule(self.delay if delay is None else delay)

    def _schedule(self, delay):
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(delay, self.flush)
        self.timer.daemon = True
        self.timer.start()

    def _save(self):
        atomic_write(self.state_file, json.dumps({"days": self.days, "oneoffs": self.oneoffs}, ensure_ascii=False))

    def flush(self) -> dict:
        with self.lock:
            if self.timer:
                self.timer.cancel(); self.timer = None
            if not self.pending():
                return self.last or {"pushed": True, "committed": False, "error": None}
            days, oneoffs = dict(self.days), dict(self.oneoffs)

            def write():
                cfg = C.load(self.vault)
                paths = [V.write_day(self.vault, cfg, date.fromisoformat(k), rec) for k, rec in sorted(days.items())]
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
                return paths

            msg = "Lock-in " + (max(days) if days else "one-offs")
            targets = [V.daily_path(self.vault, date.fromisoformat(k)) for k in days] + ([self.vault / C.HABITS_NOTE] if oneoffs else [])
            try:
                if self.sync:
                    res = self.sync(self.vault, write, msg, targets)
                else:
                    write(); res = {"committed": False, "pushed": False, "error": "git off"}
            except Exception as e:  # keep the queue, try again later
                self.last = {"committed": False, "pushed": False, "error": f"{type(e).__name__}: {e}"}
                self._schedule(max(self.delay * 5, 30))
                return self.last
            self.last = res
            if self.sync and not res.get("pushed"):
                # not on the remote yet: keep it queued. write() is idempotent, so the next sync simply
                # writes it again, even if a bot's commit forced us to drop our unpushed one.
                self._schedule(max(self.delay * 5, 30))
                return res
            # on the remote (or git is off and it's written): drop what we flushed, keep newer edits
            for k, rec in days.items():
                if self.days.get(k) == rec:
                    del self.days[k]
            for k, val in oneoffs.items():
                if self.oneoffs.get(k) == val:
                    del self.oneoffs[k]
            self._save()
            return res
