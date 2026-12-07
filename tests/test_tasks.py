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

if __name__ == "__main__": unittest.main()
