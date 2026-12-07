"""Get up to date, write our files, commit only those, push. Never touches anyone else's edits.

Rules:
- write() is idempotent: it rewrites our blocks from the queue, which is kept until a push succeeds.
  So when our own unpushed commit conflicts with a bot's, we drop that commit and simply write again.
- Uncommitted edits (yours in Obsidian, another agent's) are never stashed, reset or restored.
  If getting up to date would overwrite one, git refuses, and we try again later.
- Every git return code is checked; timeouts and a busy index.lock are handled.
"""
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

GIT_LOCK = threading.Lock()   # one git operation on the vault at a time, from any thread
OURS = ("Lock-in ", "luckyOS:")  # subjects of commits we make, so we know which ones we may drop
STALE = 600   # seconds before a leftover index.lock counts as abandoned


class R:
    def __init__(self, code: int, out: str = "", err: str = ""):
        self.returncode, self.stdout, self.stderr = code, out, err

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def why(self) -> str:
        """The line that says what went wrong: the remote's reason, a rejection or a fatal, else the last line."""
        lines = [x.strip() for x in (self.stderr or self.stdout).strip().splitlines() if x.strip()]
        for key in ("remote:", "! [rejected]", "fatal:", "error:"):
            hit = [x for x in lines if x.startswith(key) and x != "remote:"]
            if hit:
                return hit[0]
        return lines[-1] if lines else f"git exit {self.returncode}"


def _git(repo: Path, *args, timeout=60) -> R:
    r = R(1)
    for i in range(6):
        try:
            p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return R(124, "", f"git {args[0]} timed out")
        except OSError as e:
            return R(127, "", str(e))
        r = R(p.returncode, p.stdout, p.stderr)
        if r.ok or "index.lock" not in r.stderr:
            return r
        _clear_stale_lock(repo)
        time.sleep(0.2 * 2 ** i)
    return R(r.returncode, r.stdout, "git is busy: index.lock is held by another git process")


def _git_dir(repo: Path) -> Path:
    try:
        out = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=repo, capture_output=True, text=True, timeout=10).stdout.strip()
    except (subprocess.TimeoutExpired, OSError):
        out = ""
    return (repo / out) if out else repo / ".git"


def _git_running() -> bool:
    try:
        return subprocess.run(["pgrep", "-x", "git"], capture_output=True, timeout=5).returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return True   # unsure: assume busy


def _clear_stale_lock(repo: Path) -> bool:
    lock = _git_dir(repo) / "index.lock"
    try:
        if time.time() - lock.stat().st_mtime > STALE and not _git_running():
            lock.unlink()
            return True
    except OSError:
        pass
    return False


def _rel(repo: Path, paths) -> list:
    return [str(Path(p).resolve().relative_to(repo)) for p in paths]


def _has_upstream(repo: Path) -> bool:
    return _git(repo, "rev-parse", "--abbrev-ref", "@{u}", timeout=10).ok


def _counts(repo: Path):
    r = _git(repo, "rev-list", "--left-right", "--count", "HEAD...@{u}", timeout=10)
    if not r.ok:
        return None
    a, b = r.stdout.split()
    return int(a), int(b)


def _update(repo: Path):
    """Bring HEAD up to the upstream. Returns an error string, or None (up to date, or offline)."""
    if not _has_upstream(repo) or not _git(repo, "fetch", "-q").ok:
        return None   # offline: work locally, push later
    c = _counts(repo)
    if c is None:
        return "can't compare with the remote"
    ahead, behind = c
    if not behind:
        return None
    if not ahead:
        m = _git(repo, "merge", "--ff-only", "-q", "@{u}")
        return None if m.ok else "waiting for an edited file: " + m.why()
    return _rebase_aside(repo)


def _rebase_aside(repo: Path):
    """Diverged: rebase the local commits onto the upstream in a separate worktree (the real one, with your
    open edits, is never touched), dropping only our own commits that conflict (write() redoes them).
    Then move the real branch there with reset --keep, which refuses rather than overwrite an edited file."""
    up = _git(repo, "rev-parse", "@{u}", timeout=10).stdout.strip()
    if not up:
        return "can't find the remote branch"
    tmp = Path(tempfile.mkdtemp(prefix="luckyos-rebase-"))
    wt = tmp / "wt"
    try:
        if not _git(repo, "worktree", "add", "-q", "--detach", str(wt), "HEAD").ok:
            return "couldn't make a temporary worktree"
        r = _git(wt, "-c", "core.hooksPath=/dev/null", "rebase", "-q", up, timeout=120)
        for _ in range(500):
            if r.ok:
                break
            subj = _git(wt, "log", "-1", "--format=%s", "REBASE_HEAD", timeout=10).stdout.strip()
            if not subj.startswith(OURS):
                _git(wt, "rebase", "--abort")
                return "diverged from the remote on someone else's commit: needs a manual pull"
            r = _git(wt, "-c", "core.hooksPath=/dev/null", "rebase", "--skip", timeout=120)
        else:
            _git(wt, "rebase", "--abort")
            return "rebase didn't finish"
        new = _git(wt, "rev-parse", "HEAD", timeout=10).stdout.strip()
        k = _git(repo, "reset", "-q", "--keep", new)
        return None if k.ok else "waiting for an edited file: " + k.why()
    finally:
        _git(repo, "worktree", "remove", "--force", str(wt))
        _git(repo, "worktree", "prune")
        shutil.rmtree(tmp, ignore_errors=True)


def _commit(repo: Path, rel: list, message: str):
    """(committed, error). Nothing changed is not an error."""
    if not rel:
        return False, None
    a = _git(repo, "add", "--", *rel)
    if not a.ok:
        return False, "git add: " + a.why()
    if _git(repo, "diff", "--cached", "--quiet", "--", *rel).ok:
        return False, None
    c = _git(repo, "commit", "-q", "-m", message, "--", *rel)
    return (True, None) if c.ok else (False, "git commit: " + c.why())


def _push(repo: Path):
    if not _has_upstream(repo):
        return False, "no upstream branch"
    c = _counts(repo)
    if c is not None and c[0] == 0:
        return True, None   # nothing of ours waiting
    p = _git(repo, "push", "-q")
    return (True, None) if p.ok else (False, p.why())


def _keep_foreign_edits(repo: Path, targets) -> str:
    """A file we're about to write that already has edits nobody committed (you in Obsidian, an agent):
    commit those edits first, as their own commit. It's never one of ours, so it's never dropped."""
    rel = [r for r in _rel(repo, [t for t in targets if Path(t).exists()])
           if _git(repo, "status", "--porcelain", "--", r, timeout=10).stdout.strip()]
    if not rel:
        return None
    names = ", ".join(Path(r).stem for r in rel)
    did, err = _commit(repo, rel, f"Edits in {names} (kept before a luckyOS write)")
    return err


def sync(vault: Path, write, message: str, targets=()) -> dict:
    """write() writes our files and returns their paths; targets = the files it will write, if known.
    Returns committed / pushed / error, and stage when it failed:
    update = not written yet (couldn't get up to date), commit = written, not committed, push = committed here, not pushed."""
    repo = Path(vault).resolve()
    with GIT_LOCK:
        _clear_stale_lock(repo)
        committed, err = False, None
        for _ in range(3):
            err = _keep_foreign_edits(repo, targets)
            if err:
                return {"committed": committed, "pushed": False, "stage": "update", "error": err}
            up = _update(repo)
            if up:
                return {"committed": committed, "pushed": False, "stage": "update", "error": up}
            did, err = _commit(repo, _rel(repo, write()), message)
            committed = committed or did
            if err:
                return {"committed": committed, "pushed": False, "stage": "commit", "error": err}
            pushed, err = _push(repo)
            if pushed:
                return {"committed": committed, "pushed": True, "error": None}
            if _git(repo, "ls-remote", "-q", "--exit-code", "origin", timeout=20).returncode != 0:
                break   # offline: the commit waits locally, the queue keeps the data
        return {"committed": committed, "pushed": False, "stage": "push", "error": err or "not pushed"}
