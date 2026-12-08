"""`- [ ]` tasks in any vault note. One rule, shared with the page (static/index.html, taskRow + md):
a task is a line matching TASK, outside the frontmatter and outside ``` fences, counted in order from 0."""
import re
from datetime import date

TASK = re.compile(r"^(\s*[-*]\s+)\[( |x|X)\]\s+(.*?)(?:\s+✅\s+\d{4}-\d{2}-\d{2})?\s*$")


class TaskMoved(LookupError):
    """The task isn't where the page saw it any more, and its text doesn't point to exactly one other."""


def body_start(lines: list) -> int:
    """Index of the first line after the YAML frontmatter (0 if there is none)."""
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return i + 1
    return 0


def strip_frontmatter(text: str) -> str:
    lines = text.split("\n")
    return "\n".join(lines[body_start(lines):]).lstrip("\n")


def find(text: str) -> list:
    """[(line index, prefix, checked, text)] for every task, in order."""
    lines, out, fence = text.split("\n"), [], False
    for i in range(body_start(lines), len(lines)):
        line = lines[i]
        if line.startswith("```"):
            fence = not fence
            continue
        m = None if fence else TASK.match(line)
        if m:
            out.append((i, m.group(1), m.group(2) != " ", m.group(3)))
    return out


def locate(text: str, n: int, want: str) -> int:
    """Which task (index into find()) the page meant: the nth if its text still matches, else the only one with that text."""
    ts = find(text)
    if isinstance(n, int) and 0 <= n < len(ts) and ts[n][3].strip() == want.strip():
        return n
    same = [k for k, t in enumerate(ts) if t[3].strip() == want.strip()]
    if len(same) == 1:
        return same[0]
    raise TaskMoved(want)


def set_task(text: str, n: int, want: str, done: bool, day: date) -> str:
    k = locate(text, n, want)
    i, prefix, _, body = find(text)[k]
    lines = text.split("\n")
    lines[i] = f"{prefix}[x] {body} ✅ {day.isoformat()}" if done else f"{prefix}[ ] {body}"
    return "\n".join(lines)


HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


class NoSection(LookupError):
    """The heading the page added under isn't in the note (or is there twice)."""


def add_task(text: str, heading: str, body: str) -> str:
    """Add `- [ ] body` at the end of the tasks under `heading` ("" = the end of the note).
    Idempotent: if that section already has a task with this text, the note comes back unchanged."""
    lines, fence, heads = text.split("\n"), False, []
    for i in range(body_start(lines), len(lines)):
        if lines[i].startswith("```"):
            fence = not fence
        elif not fence and HEADING.match(lines[i]):
            heads.append(i)
    if heading.strip():
        at = [i for i in heads if HEADING.match(lines[i]).group(2) == heading.strip()]
        if len(at) != 1:
            raise NoSection(heading)
        a = at[0]
        b = next((i for i in heads if i > a), len(lines))
    else:
        a, b = (heads[-1] if heads else body_start(lines) - 1), len(lines)
    mine = [t for t in find(text) if a < t[0] < b]
    if any(t[3].strip() == body.strip() for t in mine):
        return text
    if mine:
        at, prefix = mine[-1][0], mine[-1][1].replace("*", "-")
    else:
        at, prefix = a, "- "
        for i in range(a + 1, b):
            if lines[i].strip():
                at = i
    lines.insert(at + 1, f"{prefix}[ ] {body.strip()}")
    return "\n".join(lines)
