import shutil, subprocess, tempfile, threading, time, unittest
from datetime import date
from pathlib import Path
from luckyos.store import Store
from luckyos import config as C, vault as v
from tests.test_vault import NOTE

class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.vault = self.tmp / "v"
        (self.vault / "luckyOS").mkdir(parents=True)
        (self.vault / C.HABITS_NOTE).write_text(NOTE)
        self.state = self.tmp / "state.json"
        self.calls = []
        def fake_sync(vault, write, msg, targets=()):
            write(); self.calls.append(msg); return {"committed": True, "pushed": True, "error": None}
        self.s = Store(self.vault, self.state, sync=fake_sync, delay=0.2)
    def tearDown(self): shutil.rmtree(self.tmp)

    def test_tick_is_readable_before_flush_and_written_once_after(self):
        d = date(2026, 12, 7)
        self.s.put_day(d, {"done": {"alpha": 1}, "note": "", "routine": None})
        self.s.put_day(d, {"done": {"alpha": 1, "beta": 1}, "note": "", "routine": None})
        self.assertEqual(self.s.day(d)["done"], {"alpha": 1, "beta": 1})
        self.assertFalse((self.vault / f"{v.DAILY}/2026-12-07.md").exists())
        time.sleep(0.5)
        self.assertEqual(self.calls, ["Lock-in 2026-12-07"])
        self.assertIn("✓ Beta", (self.vault / f"{v.DAILY}/2026-12-07.md").read_text())
        self.assertEqual(self.s.pending(), 0)

    def test_oneoff_flush_and_unknown(self):
        self.s.put_oneoff("Task one", True, date(2026, 12, 20))
        self.assertTrue([o for o in self.s.cfg()["oneoffs"] if o["label"] == "Task one"][0]["done"])
        self.s.flush()
        self.assertIn("- [x] Task one ✅ 2026-12-20", (self.vault / C.HABITS_NOTE).read_text())
        with self.assertRaises(KeyError): self.s.put_oneoff("nope", True, date(2026, 12, 20))

    def test_queue_survives_restart(self):
        self.s.put_day(date(2026, 12, 7), {"done": {"alpha": 1}, "note": "x", "routine": None})
        self.s.timer.cancel()
        s2 = Store(self.vault, self.state, sync=None, delay=5)
        self.assertEqual(s2.day(date(2026, 12, 7))["note"], "x")
        s2.flush()
        self.assertIn("> x", (self.vault / f"{v.DAILY}/2026-12-07.md").read_text())

    def test_corrupt_queue_is_kept_not_dropped(self):
        self.state.write_text('{"days": {"2026-12-07": ')
        s = Store(self.vault, self.state, sync=None, delay=5)
        self.assertEqual(s.pending(), 0)
        kept = list(self.tmp.glob("state.json.corrupt-*")); self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), '{"days": {"2026-12-07": ')

    def test_crlf_habits_note_stays_crlf(self):
        p = self.vault / C.HABITS_NOTE; p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n"))
        self.s.put_oneoff("Task one", True, date(2026, 12, 20)); self.s.flush()
        b = p.read_bytes(); self.assertIn(b"- [x] Task one \xe2\x9c\x85 2026-12-20\r\n", b); self.assertNotIn(b"\n", b.replace(b"\r\n", b""))

    def test_failed_sync_keeps_queue(self):
        def boom(vault, write, msg, targets=()): raise RuntimeError("disk")
        s = Store(self.vault, self.state, sync=boom, delay=5)
        s.put_day(date(2026, 12, 7), {"done": {"alpha": 1}, "note": "", "routine": None}); s.timer.cancel()
        self.assertEqual(s.flush()["error"], "RuntimeError: disk"); self.assertEqual(s.pending(), 1)

    def test_failed_commit_or_push_keeps_queue(self):
        for res in ({"committed": False, "pushed": False, "error": "git commit: boom"}, {"committed": True, "pushed": False, "error": "offline"}):
            s = Store(self.vault, self.state, sync=lambda v, w, m, t=(): (w(), res)[1], delay=5)
            s.put_day(date(2026, 12, 7), {"done": {"alpha": 1}, "note": "", "routine": None}); s.timer.cancel()
            self.assertEqual(s.flush(), res); self.assertEqual(s.pending(), 1); s.timer.cancel()

    def test_reads_dont_wait_for_git(self):
        def slow(vault, write, msg, targets=()):
            write(); time.sleep(2); return {"committed": True, "pushed": True, "error": None}
        s = Store(self.vault, self.state, sync=slow, delay=5)
        s.put_day(date(2026, 12, 7), {"done": {"alpha": 1}, "note": "", "routine": None}); s.timer.cancel()
        th = threading.Thread(target=s.flush); th.start(); time.sleep(0.3)
        t0 = time.time()
        s.day(date(2026, 12, 7)); s.records(date(2026, 12, 1), date(2026, 12, 8)); s.cfg(); s.pending()
        s.put_day(date(2026, 12, 8), {"done": {"alpha": 1}, "note": "", "routine": None}); s.timer.cancel()
        self.assertLess(time.time() - t0, 0.2)
        th.join(); self.assertEqual(s.pending(), 1)   # the newer day stays queued

    def test_parallel_ticks_and_flushes_one_git_at_a_time(self):
        from luckyos import gitsync as G
        run = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
        remote = self.tmp / "r.git"; run("init", "-q", "--bare", "-b", "main", str(remote))
        run("init", "-q", "-b", "main", cwd=self.vault)
        for a in (("config", "user.email", "t@t"), ("config", "user.name", "t"), ("remote", "add", "origin", str(remote))): run(*a, cwd=self.vault)
        (self.vault / "N.md").write_text("- [ ] one\n- [ ] two\n")
        run("add", "-A", cwd=self.vault); run("commit", "-qm", "init", cwd=self.vault); run("push", "-q", "-u", "origin", "main", cwd=self.vault)
        active, peak = [0], [0]
        def tracked(vault, write, msg, targets=()):
            def w():
                active[0] += 1; peak[0] = max(peak[0], active[0]); time.sleep(0.2); out = write(); active[0] -= 1; return out
            return G.sync(vault, w, msg, targets)
        s = Store(self.vault, self.state, sync=tracked, delay=60)
        ts = [threading.Thread(target=s.put_task, args=("N.md", i, t, True, date(2026, 12, 7))) for i, t in enumerate(("one", "two"))]
        ts += [threading.Thread(target=s.flush) for _ in range(3)]
        [t.start() for t in ts]; [t.join() for t in ts]
        s.flush(); s.timer and s.timer.cancel()
        self.assertEqual(peak[0], 1)
        self.assertEqual((self.vault / "N.md").read_text(), "- [x] one ✅ 2026-12-07\n- [x] two ✅ 2026-12-07\n")
        self.assertEqual(s.pending(), 0)
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=self.vault, capture_output=True, text=True).stdout.strip(), "")

    def test_overlapping_flushes_never_write_an_older_journal_last(self):
        d = date(2026, 12, 7); calls = []
        def sync(vault, write, msg, targets=()):
            calls.append(1)
            if len(calls) == 1:
                time.sleep(0.4)   # the first flush is slow to get going
            write(); return {"committed": True, "pushed": True, "error": None}
        s = Store(self.vault, self.state, sync=sync, delay=60)
        s.merge_day(d, {"note": "old"}); a = threading.Thread(target=s.flush); a.start(); time.sleep(0.1)
        s.merge_day(d, {"note": "new"}); b = threading.Thread(target=s.flush); b.start()
        a.join(); b.join(); s.timer and s.timer.cancel()
        self.assertIn("> new", (self.vault / f"{v.DAILY}/2026-12-07.md").read_text())
        self.assertEqual(s.pending(), 0)

    def test_failed_push_keeps_queue_and_reports_it(self):
        res = {"committed": True, "pushed": False, "stage": "push", "error": "remote: denied"}
        s = Store(self.vault, self.state, sync=lambda vv, w, m, t=(): (w(), res)[1], delay=60)
        s.merge_day(date(2026, 12, 7), {"note": "x"}); s.timer.cancel()
        s.flush(); s.timer.cancel()
        self.assertEqual(s.pending(), 1); self.assertEqual(s.last["stage"], "push"); self.assertEqual(s.last["error"], "remote: denied")

if __name__ == "__main__": unittest.main()
