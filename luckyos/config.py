"""The habit list lives in a vault note: a JSON block plus a markdown checklist of one-offs."""
import json
import os
import re
from datetime import date
from pathlib import Path

class UnknownOneOff(KeyError):
    """A one-off label that isn't in the habits note."""


HABITS_NOTE = os.environ.get("LUCKYOS_HABITS_NOTE", "luckyOS/habits.md")
ONEOFF_RE = re.compile(r"^- \[( |x|X)\] (.+?)(?: ✅ (\d{4}-\d{2}-\d{2}))?\s*$")


def parse(text: str) -> dict:
    m = re.search(r"```json\n(.*?)\n```", text, re.S)
    if not m:
        raise ValueError("no ```json block in the habits note")
    cfg = json.loads(m.group(1))
    ids = [h["id"] for h in cfg["habits"]]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate habit ids")
    cfg["oneoffs"] = parse_oneoffs(text)
    return cfg


def parse_oneoffs(text: str) -> list:
    out, area, inside = [], "", False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.lower().startswith("## one-offs")
            continue
        if not inside:
            continue
        if line.startswith("### "):
            area = line[4:].strip()
            continue
        m = ONEOFF_RE.match(line)
        if m:
            out.append({"area": area, "label": m.group(2).strip(), "done": m.group(1) != " ", "date": m.group(3)})
    return out


def set_oneoff(text: str, label: str, done: bool, day: date) -> str:
    lines, inside, hit = text.split("\n"), False, False
    for i, line in enumerate(lines):
        if line.startswith("## "):
            inside = line.lower().startswith("## one-offs")
        m = inside and ONEOFF_RE.match(line)
        if m and m.group(2).strip() == label:
            lines[i] = f"- [x] {label} ✅ {day.isoformat()}" if done else f"- [ ] {label}"
            hit = True
            break
    if not hit:
        raise UnknownOneOff(label)
    return "\n".join(lines)


def load(vault: Path) -> dict:
    return parse((vault / HABITS_NOTE).read_text())
