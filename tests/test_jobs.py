import json, shutil, sys, tempfile, time, unittest
from datetime import date
from pathlib import Path
from luckyos import jobs as J, vault as v
from luckyos.store import Store
from tests.test_vault import NOTE
from luckyos import config as C

AGENTS = """# Agents

## task

```
Do {task} from {path}. Report to {report}.
```

## mentoring

```
Import. Report to {report}.
```
"""

FAKE = """import sys, pathlib, re
p = sys.argv[2]
rep = re.search(r"Report to (\\S+\\.md)", p).group(1)
f = pathlib.Path(rep); f.parent.mkdir(parents=True, exist_ok=True)
f.write_text("---\\nstatus: needs-you\\n---\\nDraft ready. " + ("TOOLS-OK" if "send_message" not in sys.argv[sys.argv.index("--allowedTools") + 1] else "BAD"))
print('{"result": "ok"}')
"""


class TestJobs(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.vault = self.tmp / "v"; self.vault.mkdir()
        (self.vault / "agents.md").write_text(AGENTS)
        fake = self.tmp / "claude"
        fake.write_text(f"#!{sys.executable}\n" + FAKE); fake.chmod(0o755)
        self.j = J.Jobs(self.vault, self.tmp / "state", "agents.md", "Jobs", str(fake))
    def tearDown(self): shutil.rmtree(self.tmp)

    def test_prompts_are_read_from_the_note(self):
        p = J.prompts(AGENTS)
        self.assertEqual(p["task"], "Do {task} from {path}. Report to {report}.")
        self.assertEqual(J.fill(p["task"], {"task": "X", "path": "a.md", "report": "r.md"}), "Do X from a.md. Report to r.md.")

    def test_job_runs_and_status_comes_from_the_report(self):
        j = self.j.start("task", "Book to mentor", {"path": "a.md", "n": 0, "task": "Book to mentor"}, "k1")
        for _ in range(50):
            if self.j.list()[0]["status"] != "running": break
            time.sleep(0.1)
        got = self.j.list()[0]
        self.assertEqual(got["status"], "needs-you")
        self.assertIn("TOOLS-OK", got["report_md"])
        self.assertTrue(got["report"].startswith("Jobs/"))
        self.j.dismiss(j["id"]); self.assertEqual(self.j.list(), [])

    def test_unknown_kind_and_missing_prompt(self):
        with self.assertRaises(ValueError): self.j.start("shell", "x", {}, "k")
        (self.vault / "agents.md").write_text("# nothing")
        with self.assertRaises(J.NoPrompt): self.j.start("task", "x", {}, "k")

    def test_send_is_never_allowed(self):
        for kind in J.KINDS:
            self.assertFalse(any("send" in t or "push" in t for t in J.TOOLS[kind]))


class TestTickLog(unittest.TestCase):
    def test_ticked_task_gets_one_daily_line(self):
        tmp = Path(tempfile.mkdtemp()); vault = tmp / "v"; (vault / "luckyOS").mkdir(parents=True)
        (vault / C.HABITS_NOTE).write_text(NOTE)
        (vault / "Mentor deck.md").write_text("# Mentor\n\n## Week\n\n- [ ] **Book name to mentor:** White Nights\n")
        s = Store(vault, tmp / "q.json", sync=None, delay=60)
        s.put_task("Mentor deck.md", 0, "**Book name to mentor:** White Nights", True, date(2026, 12, 12))
        s.flush(); s.put_task("Mentor deck.md", 0, "**Book name to mentor:** White Nights", True, date(2026, 12, 12)); s.flush()
        daily = (vault / v.DAILY / "2026-12-12.md").read_text()
        self.assertEqual(daily.count("- Done: Book name to mentor: White Nights ([[Mentor deck]], ticked in luckyOS)"), 1)
        shutil.rmtree(tmp)
