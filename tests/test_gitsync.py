import os, shutil, subprocess, tempfile, time, unittest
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
        r = sync(self.me, write, "Lock-in 2026-12-07")
        self.assertTrue(r["pushed"], r)
        t = (self.me / "a.md").read_text()
        self.assertNotIn("<<<<", t); self.assertIn("bot", t); self.assertIn("checkin", t)

    def test_only_our_files_committed(self):
        (self.me / "other.md").write_text("dirty\n")
        r = sync(self.me, self.w(), "Lock-in 2026-12-07")
        self.assertTrue(r["committed"]); self.assertTrue(r["pushed"], r)
        self.assertIn("other.md", g(self.me, "status", "--porcelain"))
        self.assertEqual((self.me / "other.md").read_text(), "dirty\n")
        self.assertEqual(g(self.me, "show", "--name-only", "--format=", "HEAD").split(), ["a.md"])

    def test_bot_pushed_meanwhile(self):
        (self.bot / "b.md").write_text("bot\n"); g(self.bot, "add", "."); g(self.bot, "commit", "-qm", "bot"); g(self.bot, "push", "-q")
        r = sync(self.me, self.w(), "Lock-in 2026-12-07")
        self.assertTrue(r["pushed"], r); self.assertTrue((self.me / "b.md").exists())

    def test_offline_keeps_local_commit(self):
        shutil.rmtree(self.remote)
        r = sync(self.me, self.w(), "Lock-in 2026-12-07")
        self.assertTrue(r["committed"]); self.assertFalse(r["pushed"]); self.assertTrue(r["error"]); self.assertEqual(r["stage"], "push")
        self.assertIn("Lock-in 2026-12-07", g(self.me, "log", "-1", "--format=%s"))

    def test_nothing_changed_still_pushes_earlier_commit(self):
        r = sync(self.me, lambda: [self.me / "a.md"], "Lock-in 2026-12-07")
        self.assertFalse(r["committed"]); self.assertTrue(r["pushed"], r)

    def idem(self, line="checkin"):
        def write():
            p = self.me / "a.md"; t = p.read_text().replace(line + "\n", ""); p.write_text(t + line + "\n"); return [p]
        return write

    def counts(self):
        g(self.me, "fetch", "-q"); return g(self.me, "rev-list", "--left-right", "--count", "HEAD...@{u}").split()

    def test_offline_then_bot_edit_same_note_recovers(self):
        url = g(self.me, "remote", "get-url", "origin").strip()
        g(self.me, "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        r = sync(self.me, self.idem(), "Lock-in 2026-12-07"); self.assertTrue(r["committed"]); self.assertFalse(r["pushed"])
        g(self.me, "remote", "set-url", "origin", url)
        (self.bot / "a.md").write_text("a\nbot\n"); g(self.bot, "commit", "-qam", "bot"); g(self.bot, "push", "-q")
        for _ in range(2):
            r = sync(self.me, self.idem(), "Lock-in 2026-12-07"); self.assertTrue(r["pushed"], r)
        self.assertEqual(self.counts(), ["0", "0"])
        self.assertEqual((self.me / "a.md").read_text(), "a\nbot\ncheckin\n")

    def test_unsaved_edit_in_the_same_note_survives(self):
        (self.me / "a.md").write_text("a\nmy unsaved line\n")
        (self.bot / "b.md").write_text("bot\n"); g(self.bot, "add", "."); g(self.bot, "commit", "-qm", "bot"); g(self.bot, "push", "-q")
        r = sync(self.me, self.idem(), "Lock-in 2026-12-07", targets=[self.me / "a.md"]); self.assertTrue(r["pushed"], r)
        self.assertEqual((self.me / "a.md").read_text(), "a\nmy unsaved line\ncheckin\n")
        self.assertIn("kept before a luckyOS write", g(self.me, "log", "--format=%s"))
        self.assertEqual(self.counts(), ["0", "0"])

    def test_unsaved_edit_conflicting_with_bot_is_never_lost(self):
        (self.me / "a.md").write_text("a\nmine\n")
        (self.bot / "a.md").write_text("a\nbot\n"); g(self.bot, "commit", "-qam", "bot"); g(self.bot, "push", "-q")
        r = sync(self.me, self.idem(), "Lock-in 2026-12-07", targets=[self.me / "a.md"])
        self.assertFalse(r["pushed"]); self.assertTrue(r["error"])
        self.assertIn("mine", g(self.me, "show", "HEAD~0:a.md") + (self.me / "a.md").read_text())
        self.assertNotIn("<<<<", (self.me / "a.md").read_text())

    def test_stale_index_lock_is_recovered(self):
        lock = self.me / ".git/index.lock"; lock.write_text(""); old = time.time() - 3600; os.utime(lock, (old, old))
        r = sync(self.me, self.idem(), "Lock-in 2026-12-07"); self.assertTrue(r["committed"] and r["pushed"], r)
        self.assertFalse(lock.exists())

    def test_fresh_lock_is_left_alone(self):
        lock = self.me / ".git/index.lock"; lock.write_text("")
        import luckyos.gitsync as G; sleep = G.time.sleep; G.time.sleep = lambda s: None
        try: r = sync(self.me, self.idem(), "Lock-in 2026-12-07")
        finally: G.time.sleep = sleep
        self.assertFalse(r["committed"]); self.assertIn("index.lock", r["error"]); self.assertTrue(lock.exists())

    def test_symlinked_vault_still_commits(self):
        link = self.tmp / "link"; link.symlink_to(self.me)
        def write():
            p = link / "a.md"; p.write_text("a\nvia link\n"); return [p]
        r = sync(link, write, "Lock-in 2026-12-07"); self.assertTrue(r["committed"] and r["pushed"], r)
        self.assertEqual(g(self.me, "status", "--porcelain", "a.md"), "")

if __name__ == "__main__": unittest.main()
