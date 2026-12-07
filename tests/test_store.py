import shutil, tempfile, time, unittest
from datetime import date
from pathlib import Path
from luckyos.store import Store
from luckyos import config as C
from tests.test_vault import NOTE

class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.vault = self.tmp / "v"
        (self.vault / "luckyOS").mkdir(parents=True)
        (self.vault / C.HABITS_NOTE).write_text(NOTE)
        self.state = self.tmp / "state.json"
        self.calls = []
        def fake_sync(vault, write, msg):
            write(); self.calls.append(msg); return {"committed": True, "pushed": True, "error": None}
        self.s = Store(self.vault, self.state, sync=fake_sync, delay=0.2)
    def tearDown(self): shutil.rmtree(self.tmp)

    def test_tick_is_readable_before_flush_and_written_once_after(self):
        d = date(2026, 12, 7)
        self.s.put_day(d, {"done": {"walk": 1}, "note": "", "routine": None})
        self.s.put_day(d, {"done": {"walk": 1, "read": 1}, "note": "", "routine": None})
        self.assertEqual(self.s.day(d)["done"], {"walk": 1, "read": 1})
        self.assertFalse((self.vault / "01 Daily/2026-12-07.md").exists())
        time.sleep(0.5)
        self.assertEqual(self.calls, ["Lock-in 2026-12-07"])
        self.assertIn("✓ Read", (self.vault / "01 Daily/2026-12-07.md").read_text())
        self.assertEqual(self.s.pending(), 0)

    def test_oneoff_flush_and_unknown(self):
        self.s.put_oneoff("Dentist in December", True, date(2026, 12, 20))
        self.assertTrue([o for o in self.s.cfg()["oneoffs"] if o["label"] == "Dentist in December"][0]["done"])
        self.s.flush()
        self.assertIn("- [x] Dentist in December ✅ 2026-12-20", (self.vault / C.HABITS_NOTE).read_text())
        with self.assertRaises(KeyError): self.s.put_oneoff("nope", True, date(2026, 12, 20))

    def test_queue_survives_restart(self):
        self.s.put_day(date(2026, 12, 7), {"done": {"walk": 1}, "note": "x", "routine": None})
        self.s.timer.cancel()
        s2 = Store(self.vault, self.state, sync=None, delay=5)
        self.assertEqual(s2.day(date(2026, 12, 7))["note"], "x")
        s2.flush()
        self.assertIn("> x", (self.vault / "01 Daily/2026-12-07.md").read_text())

    def test_failed_sync_keeps_queue(self):
        def boom(vault, write, msg): raise RuntimeError("disk")
        s = Store(self.vault, self.state, sync=boom, delay=5)
        s.put_day(date(2026, 12, 7), {"done": {"walk": 1}, "note": "", "routine": None}); s.timer.cancel()
        self.assertEqual(s.flush()["error"], "disk"); self.assertEqual(s.pending(), 1)

if __name__ == "__main__": unittest.main()
