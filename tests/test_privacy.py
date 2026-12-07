"""Fails if a personal word lands in a tracked file.

The words themselves never live in the repo: put one per line in an untracked
`local.denylist` (git-ignored) or in env LUCKYOS_DENYLIST (comma-separated).
With neither, the test is skipped.
"""
import os, subprocess, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def words():
    w = [x for x in os.environ.get("LUCKYOS_DENYLIST", "").split(",")]
    f = ROOT / "local.denylist"
    if f.exists():
        w += f.read_text().splitlines()
    return sorted({x.strip().lower() for x in w if x.strip() and not x.startswith("#")})


class TestPrivacy(unittest.TestCase):
    def test_no_personal_words_in_tracked_files(self):
        deny = words()
        if not deny:
            self.skipTest("no local.denylist")
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        hits = []
        for rel in files:
            try:
                text = (ROOT / rel).read_text(errors="ignore").lower()
            except OSError:
                continue
            hits += [f"{rel}: {w}" for w in deny if w in text]
        self.assertEqual(hits, [], "personal words in tracked files")


if __name__ == "__main__":
    unittest.main()
