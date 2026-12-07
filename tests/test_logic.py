import unittest
from datetime import date
from luckyos import logic as L

CFG = {"start": "2026-12-07", "end": "2027-02-07", "target": 0.8, "routines": {"a": {"label": "Day A", "heading": "day a"}, "b": {"label": "Day B", "heading": "day b", "days": [5, 6], "short": "B"}}, "habits": [
    {"id": "alpha", "label": "Alpha", "kind": "daily", "routine": "both", "when": "morning"},
    {"id": "beta", "label": "Beta", "kind": "daily", "routine": "a", "when": "day"},
    {"id": "b-only", "label": "B only", "kind": "daily", "routine": "b", "when": "day"},
    {"id": "delta", "label": "Delta", "kind": "daily", "routine": "b", "when": "day", "days": [6]},
    {"id": "gamma", "label": "Gamma", "kind": "weekly", "n": 1},
    {"id": "epsilon", "label": "Epsilon", "kind": "monthly", "n": 1},
    {"id": "parked-one", "label": "Parked one", "kind": "weekly", "n": 1, "parked": True}]}
D = lambda s: date.fromisoformat(s)
rec = lambda *ids, **kw: {"done": {i: 1 for i in ids}, "note": "", **kw}

class TestLogic(unittest.TestCase):
    def test_routine_by_weekday_and_override(self):
        self.assertEqual(L.routine_for(CFG, D("2026-12-07"), None), "a")       # Mon
        self.assertEqual(L.routine_for(CFG, D("2026-12-12"), None), "b")       # Sat
        self.assertEqual(L.routine_for(CFG, D("2026-12-12"), {"routine": "a"}), "a")

    def test_due_lists(self):
        ids = lambda d, r: [h["id"] for h in L.daily_due(CFG, D(d), r)]
        self.assertEqual(ids("2026-12-07", "a"), ["alpha", "beta"])
        self.assertEqual(ids("2026-12-12", "b"), ["alpha", "b-only"])          # Sat: no delta
        self.assertEqual(ids("2026-12-13", "b"), ["alpha", "b-only", "delta"])  # Sun

    def test_week_and_month_periods(self):
        h = CFG["habits"][4]
        self.assertEqual(L.period(h, D("2026-12-09")), (D("2026-12-07"), D("2026-12-13")))
        self.assertEqual(L.period(CFG["habits"][5], D("2026-12-09")), (D("2026-12-01"), D("2026-12-31")))

    def test_season_score_counts_routines_and_weeks(self):
        recs = {"2026-12-07": rec("alpha", "beta", "gamma"), "2026-12-08": rec("alpha")}
        s = L.season(CFG, recs, D("2026-12-09"))
        # past days: Mon 2/2, Tue 1/2 → 3/4; today Wed nothing ticked → not counted yet; week not over, study met → counts 1/1
        self.assertEqual((s["got"], s["exp"]), (4, 5))
        self.assertEqual(s["score"], 80)

    def test_override_routine_used_for_past_days(self):
        recs = {"2026-12-07": rec("alpha", "b-only", routine="b")}
        s = L.season(CFG, recs, D("2026-12-08"))
        self.assertEqual((s["got"], s["exp"]), (2, 2))

    def test_missing_week_counts_after_it_ends(self):
        s = L.season(CFG, {}, D("2026-12-14"))
        self.assertIn("gamma", [m["id"] for m in s["missed_weeks"]])

    def test_never_miss_twice(self):
        recs = {"2026-12-07": rec("alpha"), "2026-12-08": rec("alpha")}   # read missed Mon + Tue
        s = L.season(CFG, recs, D("2026-12-09"))
        self.assertEqual([b["id"] for b in s["breaks"]], ["beta"])
        recs = {"2026-12-07": rec("alpha", "beta"), "2026-12-08": rec("alpha")}  # read missed once
        s = L.season(CFG, recs, D("2026-12-09"))
        self.assertEqual([w["id"] for w in s["warnings"]], ["beta"])

    def test_b_days_dont_break_a_chain(self):
        # beta is A-only: Fri done, Sat–Sun are B days, Mon missed → only one miss in a row
        recs = {d: rec("alpha", "beta") for d in ("2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11")}
        s = L.season(CFG, recs, D("2026-12-15"))
        self.assertNotIn("beta", [b["id"] for b in s["breaks"]])

    def test_partial_first_period_not_counted(self):
        cfg = {**CFG, "start": "2026-11-30"}   # last day of November, a Monday
        s = L.season(cfg, {}, D("2026-12-02"))
        self.assertNotIn("epsilon", [m["id"] for m in s["missed_weeks"]])
        cfg = {**CFG, "start": "2026-12-12"}   # Saturday: 2 of 7 days, weekly not counted that week
        self.assertEqual(L.target(cfg, CFG["habits"][4], D("2026-12-07"), D("2026-12-13")), 0)

    def test_parked_never_scored(self):
        s = L.season(CFG, {}, D("2026-12-21"))
        self.assertNotIn("parked-one", [m["id"] for m in s["missed_weeks"]])

    def test_before_start(self):
        self.assertIsNone(L.season(CFG, {}, D("2026-12-01"))["score"])

if __name__ == "__main__": unittest.main()
