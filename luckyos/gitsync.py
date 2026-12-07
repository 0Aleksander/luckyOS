"""Pull, write, commit only the check-in files, push.

The write is a callback, so if a bot touched the same note in the seconds
between our pull and our push, we drop our commit, pull, and write again
instead of leaving conflict markers in the vault.
"""
import subprocess
from pathlib import Path


def _git(repo: Path, *args, timeout=60):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=timeout)


def _pull(repo: Path) -> bool:
    r = _git(repo, "pull", "--rebase", "--autostash", "-q")
    if r.returncode != 0 and (repo / ".git" / "rebase-merge").exists():
        _git(repo, "rebase", "--abort")
    return r.returncode == 0


def _commit(repo: Path, write, message: str):
    rel = [str(Path(p).relative_to(repo)) for p in write()]
    _git(repo, "add", "--", *rel)
    ok = _git(repo, "commit", "-q", "-m", message, "--", *rel).returncode == 0
    return ok, rel


def _push(repo: Path):
    try:
        r = _git(repo, "push", "-q")
        return r.returncode == 0, (r.stderr or r.stdout).strip() or None
    except subprocess.TimeoutExpired:
        return False, "push timed out"


def sync(vault: Path, write, message: str) -> dict:
    """write() writes the files and returns their paths."""
    _pull(vault)  # best effort; offline is fine
    committed, rel = _commit(vault, write, message)
    pushed, err = _push(vault)
    if not pushed and _git(vault, "ls-remote", "-q", "--exit-code", "origin").returncode == 0:
        # remote is reachable: someone pushed meanwhile
        if not _pull(vault) and committed:
            _git(vault, "reset", "-q", "--soft", "HEAD~1")
            _git(vault, "restore", "--staged", "--worktree", "--", *rel)
            _pull(vault)
            committed, rel = _commit(vault, write, message)
        pushed, err = _push(vault)
    return {"committed": committed, "pushed": pushed, "error": None if pushed else err}
