import os, shutil, subprocess, tempfile, unittest
from pathlib import Path
from luckyos.gitsync import sync

def g(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout

class TestSync(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.remote = self.tmp / "remote.git"; g(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.me = self.tmp / "me"; self.bot = self.tmp / "bot"
        g(self.tmp, "clone", "-q", str(self.remote), str(self.me))
        for c in (self.me,):
            g(c, "config", "user.email", "t@t"); g(c, "config", "user.name", "t"); g(c, "checkout", "-q", "-b", "main")
        (self.me / "a.md").write_text("a\n"); (self.me / "other.md").write_text("o\n")
        g(self.me, "add", "."); g(self.me, "commit", "-qm", "init"); g(self.me, "push", "-q", "-u", "origin", "main")
        g(self.tmp, "clone", "-q", str(self.remote), str(self.bot))
        g(self.bot, "config", "user.email", "b@b"); g(self.bot, "config", "user.name", "b")
    def tearDown(self): shutil.rmtree(self.tmp)

    def w(self, text="checkin\n"):
        def write():
            p = self.me / "a.md"; p.write_text(p.read_text() + text); return [p]
        return write

    def test_conflict_with_bot_is_rewritten_not_marked(self):
        orig_pull_done = {"n": 0}
        def write():
            # bot appends to the same file right after our pull
            if orig_pull_done["n"] == 0:
                (self.bot / "a.md").write_text("a\nbot\n"); g(self.bot, "commit", "-qam", "bot"); g(self.bot, "push", "-q")
            orig_pull_done["n"] += 1
            p = self.me / "a.md"; p.write_text(p.read_text() + "checkin\n"); return [p]
        r = sync(self.me, write, "Check-in")
        self.assertTrue(r["pushed"], r)
        t = (self.me / "a.md").read_text()
        self.assertNotIn("<<<<", t); self.assertIn("bot", t); self.assertIn("checkin", t)

    def test_only_our_files_committed(self):
        (self.me / "other.md").write_text("dirty\n")
        r = sync(self.me, self.w(), "Check-in")
        self.assertTrue(r["committed"]); self.assertTrue(r["pushed"], r)
        self.assertIn("other.md", g(self.me, "status", "--porcelain"))
        self.assertEqual((self.me / "other.md").read_text(), "dirty\n")
        self.assertEqual(g(self.me, "show", "--name-only", "--format=", "HEAD").split(), ["a.md"])

    def test_bot_pushed_meanwhile(self):
        (self.bot / "b.md").write_text("bot\n"); g(self.bot, "add", "."); g(self.bot, "commit", "-qm", "bot"); g(self.bot, "push", "-q")
        r = sync(self.me, self.w(), "Check-in")
        self.assertTrue(r["pushed"], r); self.assertTrue((self.me / "b.md").exists())

    def test_offline_keeps_local_commit(self):
        shutil.rmtree(self.remote)
        r = sync(self.me, self.w(), "Check-in")
        self.assertTrue(r["committed"]); self.assertFalse(r["pushed"]); self.assertTrue(r["error"])
        self.assertIn("Check-in", g(self.me, "log", "-1", "--format=%s"))

    def test_nothing_changed_still_pushes_earlier_commit(self):
        r = sync(self.me, lambda: [self.me / "a.md"], "Check-in")
        self.assertFalse(r["committed"]); self.assertTrue(r["pushed"], r)

if __name__ == "__main__": unittest.main()
