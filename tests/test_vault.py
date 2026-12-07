import tempfile, unittest
from datetime import date, datetime
from pathlib import Path
from luckyos import vault as v, config as c

NOTE = '''# luckyOS habits

```json
{"start": "2026-12-06", "end": "2027-02-07", "target": 0.8, "routines": {"a": {"label": "Day A", "heading": "day a"}, "b": {"label": "Day B", "heading": "day b", "days": [5, 6], "short": "B"}}, "habits": [
 {"id": "alpha", "label": "Alpha", "kind": "daily", "routine": "both", "when": "morning"},
 {"id": "beta", "label": "Beta", "kind": "daily", "routine": "a", "when": "day"},
 {"id": "gamma", "label": "Gamma", "kind": "weekly", "n": 1}]}
```

## One-offs (till 7 Feb)

### Area
- [ ] Task one
- [x] Task two ✅ 2026-11-16

## Changes
- [ ] not a one-off
'''

class TestConfig(unittest.TestCase):
    def test_parse(self):
        cfg = c.parse(NOTE)
        self.assertEqual(len(cfg["habits"]), 3)
        self.assertEqual(cfg["oneoffs"], [
            {"area": "Area", "label": "Task one", "done": False, "date": None},
            {"area": "Area", "label": "Task two", "done": True, "date": "2026-11-16"}])

    def test_set_oneoff(self):
        t = c.set_oneoff(NOTE, "Task one", True, date(2026, 12, 6))
        self.assertIn("- [x] Task one ✅ 2026-12-06", t)
        t = c.set_oneoff(t, "Task two", False, date(2026, 12, 6))
        self.assertIn("- [ ] Task two\n", t)
        self.assertIn("- [ ] not a one-off", t)
        with self.assertRaises(KeyError): c.set_oneoff(NOTE, "not a one-off", True, date(2026, 12, 6))


class TestVault(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.vault = Path(self.tmp.name); self.cfg = c.parse(NOTE)
    def tearDown(self): self.tmp.cleanup()

    def test_after_midnight_counts_as_yesterday(self):
        self.assertEqual(v.checkin_date(datetime(2026, 12, 5, 3, 30)), date(2026, 12, 4))
        self.assertEqual(v.checkin_date(datetime(2026, 12, 5, 4, 0)), date(2026, 12, 5))

    def test_render_a_day(self):
        b = v.render_day(self.cfg, date(2026, 12, 7), {"done": {"alpha": 1, "gamma": 1}, "note": "good day"})
        self.assertIn("## Lock-in · day a · 1/2", b)
        self.assertIn("- ✓ Alpha", b); self.assertIn("- · Beta", b)
        self.assertIn("This week: Gamma", b); self.assertIn("> good day", b)

    def test_render_b_day(self):
        b = v.render_day(self.cfg, date(2026, 12, 12), {"done": {}, "note": ""})
        self.assertIn("day b · 0/1", b); self.assertNotIn("Beta", b)

    def test_roundtrip_with_nasty_note(self):
        rec = {"done": {"alpha": 1}, "note": "line one\n# not a heading\n--> sneaky <!-- x", "routine": "b"}
        p = self.vault / f"{v.DAILY}/2026-12-07.md"; p.parent.mkdir(); p.write_text("# 2026-12-07\n\n- bot line\n")
        v.write_day(self.vault, self.cfg, date(2026, 12, 7), rec)
        v.write_day(self.vault, self.cfg, date(2026, 12, 7), rec)
        t = p.read_text()
        self.assertEqual(t.count(v.START), 1); self.assertTrue(t.startswith("# 2026-12-07\n\n" + v.START))
        self.assertIn("- bot line", t); self.assertIn("> # not a heading", t)
        self.assertEqual(v.read_day(self.vault, date(2026, 12, 7)), rec)

    def test_creates_missing_note_and_reads_range(self):
        v.write_day(self.vault, self.cfg, date(2026, 12, 8), {"done": {"beta": 1}, "note": ""})
        self.assertTrue((self.vault / f"{v.DAILY}/2026-12-08.md").read_text().startswith("# 2026-12-08\n"))
        r = v.records(self.vault, date(2026, 12, 6), date(2026, 12, 9))
        self.assertEqual(list(r), ["2026-12-08"])

if __name__ == "__main__": unittest.main()
