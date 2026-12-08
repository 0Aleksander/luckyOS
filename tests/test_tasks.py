import unittest
from datetime import date
from luckyos import tasks as T

D = date(2026, 1, 5)

class TestTasks(unittest.TestCase):
    def test_fenced_duplicate_is_skipped(self):
        t = "# N\n\n```\n- [ ] send\n```\n\n- [ ] send\n"
        self.assertEqual(len(T.find(t)), 1)
        out = T.set_task(t, 0, "send", True, D)
        self.assertIn("```\n- [ ] send\n```", out); self.assertIn("\n- [x] send ✅ 2026-01-05\n", out)

    def test_second_duplicate_is_ticked(self):
        t = "- [ ] same\n- [ ] same\n"
        self.assertEqual(T.set_task(t, 1, "same", True, D), "- [ ] same\n- [x] same ✅ 2026-01-05\n")
        with self.assertRaises(T.TaskMoved): T.set_task(t, 5, "same", True, D)   # ambiguous

    def test_spacing_and_frontmatter(self):
        t = "---\ntags: [x]\n- [ ] not a task\n---\n-  [x]  spaced ✅ 2026-01-01\n"
        self.assertEqual([x[3] for x in T.find(t)], ["spaced"])
        self.assertTrue(T.set_task(t, 0, "spaced", False, D).endswith("-  [ ] spaced\n"))
        self.assertEqual(T.strip_frontmatter(t), "-  [x]  spaced ✅ 2026-01-01\n")

    def test_moved_task_found_by_text(self):
        t = "- [ ] new one\n- [ ] mine\n"
        self.assertIn("- [x] mine", T.set_task(t, 0, "mine", True, D))

    def test_add_task_to_section(self):
        t = "---\nx: 1\n---\n# Today\n\n## 1 · Morning\n\n- [x] pitch ✅ 2026-12-08\n- [ ] call\n\n## 2 · School\n\nJust words.\n\n## Not today\n\nLater.\n"
        out = T.add_task(t, "1 · Morning", "  ring home ")
        self.assertIn("- [ ] call\n- [ ] ring home\n\n## 2", out)
        self.assertEqual(T.add_task(out, "1 · Morning", "ring home"), out)   # idempotent
        self.assertIn("Just words.\n- [ ] labs\n\n## Not", T.add_task(t, "2 · School", "labs"))
        self.assertTrue(T.add_task(t, "", "end").endswith("Later.\n- [ ] end\n"))
        with self.assertRaises(T.NoSection): T.add_task(t, "Gone", "x")
        self.assertEqual(T.add_task("", "", "a"), "- [ ] a\n")

if __name__ == "__main__": unittest.main()
