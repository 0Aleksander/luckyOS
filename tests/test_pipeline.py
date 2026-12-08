import unittest
from luckyos import pipeline as PL

NOTE = """---
type: project
---

# Pipeline

## Leads

| ID | Name | Org | Stage | Next | Due | Contact | Channel | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| acme | Ana | Acme | talking | Send the offer | 2026-12-08 | a@x | Email | Acme |
| bolt | Bo | Bolt | weird |  |  | b@x | Email |  |

## Log

| Date | Lead | Who | What |
| --- | --- | --- | --- |
| 2026-12-01 | acme | me | First mail |
| 2026-12-03 | acme | them | Replied |
| 2026-12-04 | acme | note | Thought about it |

## Cold mail

| Batch | When | Sent | Replies | What came of it |
| --- | --- | --- | --- | --- |
| One | Dec | 10 | 2 | Acme |
"""


class TestPipeline(unittest.TestCase):
    def test_parse(self):
        d = PL.parse(NOTE)
        a, b = d["leads"]
        self.assertEqual((a["id"], a["stage"], a["last"]), ("acme", "talking", "2026-12-03"))   # notes don't count as contact
        self.assertEqual((b["stage"], b["last"]), ("todo", None))   # unknown stage reads as todo
        self.assertEqual(len(d["log"]), 3); self.assertEqual(d["cold"][0]["sent"], "10"); self.assertEqual(d["events"], [])

    def test_ops_are_idempotent(self):
        ops = [PL.check({"kind": "log", "lead": "acme", "date": "2026-12-08", "who": "me", "what": "Sent | the offer"}),
               PL.check({"kind": "next", "lead": "acme", "next": "", "due": ""}),
               PL.check({"kind": "stage", "lead": "bolt", "stage": "sent"})]
        once = PL.apply_all(NOTE, ops)
        self.assertEqual(once, PL.apply_all(once, ops))
        d = PL.parse(once)
        self.assertEqual(d["log"][-1]["what"], "Sent / the offer")   # a pipe can't break the table
        self.assertEqual(d["leads"][0]["next"], ""); self.assertEqual(d["leads"][0]["last"], "2026-12-08")
        self.assertEqual(d["leads"][1]["stage"], "sent")
        self.assertIn("## Cold mail", once); self.assertEqual(once.count("| 2026-12-08 | acme | me |"), 1)

    def test_check_refuses(self):
        for bad in ({"kind": "drop"}, {"kind": "stage", "lead": "acme", "stage": "won"}, {"kind": "stage", "lead": "../x", "stage": "sent"},
                    {"kind": "log", "lead": "acme", "date": "2026-13-01", "who": "me", "what": "x"},
                    {"kind": "log", "lead": "acme", "date": "2026-12-01", "who": "bot", "what": "x"},
                    {"kind": "log", "lead": "acme", "date": "2026-12-01", "who": "me", "what": "  "}):
            with self.assertRaises(ValueError, msg=bad):
                PL.check(bad)

    def test_missing_lead(self):
        with self.assertRaises(PL.Missing):
            PL.apply(NOTE, PL.check({"kind": "stage", "lead": "gone", "stage": "sent"}))
        self.assertEqual(PL.apply_all(NOTE, [PL.check({"kind": "stage", "lead": "gone", "stage": "sent"})]), NOTE)


if __name__ == "__main__":
    unittest.main()
