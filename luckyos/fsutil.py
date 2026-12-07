"""Safe file writes: a crash or a full disk never leaves half a note behind, and a note keeps its line endings."""
import os
import tempfile
from pathlib import Path


def read(p: Path) -> tuple:
    """(text with \\n line endings, the file's own line ending)."""
    raw = Path(p).read_text(encoding="utf-8", newline="")
    nl = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), nl


def atomic_write(p: Path, text: str, nl: str = "\n"):
    """Write to a temp file next to it, fsync, then swap it in with one rename."""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text.replace("\n", nl) if nl != "\n" else text)
            f.flush()
            os.fsync(f.fileno())
        if p.exists():
            os.chmod(tmp, p.stat().st_mode & 0o7777)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
