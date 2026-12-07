import tempfile, unittest
from datetime import date, datetime
from pathlib import Path
from luckyos import vault as v, config as c

NOTE = '''# luckyOS habits

```json
{"start": "2026-12-06", "end": "2027-02-07", "target": 0.8, "routines": {"solo": {"label": "Solo day", "heading": "solo day"}, "pair": {"label": "Guest here", "heading": "guest day", "days": [4, 5, 6], "short": "G"}}, "habits": [
 {"id": "walk", "label": "Walk", "kind": "daily", "routine": "both", "when": "morning"},
 {"id": "read", "label": "Read", "kind": "daily", "routine": "solo", "when": "day"},
 {"id": "study", "label": "Study", "kind": "weekly", "n": 1}]}
```

## One-offs (till 7 Feb)

### Health
- [ ] Dentist in December
- [x] Gym cancelled ✅ 2026-11-16

## Changes
- [ ] not a one-off
'''

class TestConfig(unittest.TestCase):
    def test_parse(self):
        cfg = c.parse(NOTE)
        self.assertEqual(len(cfg["habits"]), 3)
        self.assertEqual(cfg["oneoffs"], [
            {"area": "Health", "label": "Dentist in December", "done": False, "date": None},
            {"area": "Health", "label": "Gym cancelled", "done": True, "date": "2026-11-16"}])

    def test_set_oneoff(self):
        t = c.set_oneoff(NOTE, "Dentist in December", True, date(2026, 12, 6))
        self.assertIn("- [x] Dentist in December ✅ 2026-12-06", t)
        t = c.set_oneoff(t, "Gym cancelled", False, date(2026, 12, 6))
        self.assertIn("- [ ] Gym cancelled\n", t)
        self.assertIn("- [ ] not a one-off", t)
        with self.assertRaises(KeyError): c.set_oneoff(NOTE, "not a one-off", True, date(2026, 12, 6))


class TestVault(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.vault = Path(self.tmp.name); self.cfg = c.parse(NOTE)
    def tearDown(self): self.tmp.cleanup()

    def test_after_midnight_counts_as_yesterday(self):
        self.assertEqual(v.checkin_date(datetime(2026, 12, 5, 3, 30)), date(2026, 12, 4))
        self.assertEqual(v.checkin_date(datetime(2026, 12, 5, 4, 0)), date(2026, 12, 5))

    def test_render_solo_day(self):
        b = v.render_day(self.cfg, date(2026, 12, 7), {"done": {"walk": 1, "study": 1}, "note": "good day"})
        self.assertIn("## Lock-in · solo day · 1/2", b)
        self.assertIn("- ✓ Walk", b); self.assertIn("- · Read", b)
        self.assertIn("This week: Study", b); self.assertIn("> good day", b)

    def test_render_pair_day(self):
        b = v.render_day(self.cfg, date(2026, 12, 11), {"done": {}, "note": ""})
        self.assertIn("guest day · 0/1", b); self.assertNotIn("Read", b)

    def test_roundtrip_with_nasty_note(self):
        rec = {"done": {"walk": 1}, "note": "line one\n# not a heading\n--> sneaky <!-- x", "routine": "pair"}
        p = self.vault / "01 Daily/2026-12-07.md"; p.parent.mkdir(); p.write_text("# 2026-12-07\n\n- bot line\n")
        v.write_day(self.vault, self.cfg, date(2026, 12, 7), rec)
        v.write_day(self.vault, self.cfg, date(2026, 12, 7), rec)
        t = p.read_text()
        self.assertEqual(t.count(v.START), 1); self.assertTrue(t.startswith("# 2026-12-07\n\n" + v.START))
        self.assertIn("- bot line", t); self.assertIn("> # not a heading", t)
        self.assertEqual(v.read_day(self.vault, date(2026, 12, 7)), rec)

    def test_creates_missing_note_and_reads_range(self):
        v.write_day(self.vault, self.cfg, date(2026, 12, 8), {"done": {"read": 1}, "note": ""})
        self.assertTrue((self.vault / "01 Daily/2026-12-08.md").read_text().startswith("# 2026-12-08\n"))
        r = v.records(self.vault, date(2026, 12, 6), date(2026, 12, 9))
        self.assertEqual(list(r), ["2026-12-08"])

if __name__ == "__main__": unittest.main()
