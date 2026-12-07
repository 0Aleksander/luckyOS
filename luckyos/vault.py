"""Daily notes are the database: one marked block per day, JSON in the marker, readable list below."""
import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from . import logic
from .fsutil import atomic_write, read

START = "<!-- checkin:start"
END = "<!-- checkin:end -->"
DAILY = os.environ.get("LUCKYOS_DAILY_DIR", "Daily")


def checkin_date(now: datetime) -> date:
    """Before 04:00 still counts as the previous day."""
    return (now - timedelta(days=1)).date() if now.hour < 4 else now.date()


def daily_path(vault: Path, day: date) -> Path:
    return vault / DAILY / f"{day.isoformat()}.md"


def clean(text: str) -> str:
    one = " ".join(str(text or "").split())
    return re.sub(r"^[#\->\s]+", "", one).strip()


def render_day(cfg: dict, day: date, rec: dict) -> str:
    rec = {"done": {k: v for k, v in (rec.get("done") or {}).items() if v}, "note": rec.get("note") or "",
           "routine": rec.get("routine")}
    data = json.dumps(rec, ensure_ascii=False).replace(">", "\\u003e")
    routine = logic.routine_for(cfg, day, rec)
    due = logic.daily_due(cfg, day, routine)
    got = sum(1 for h in due if rec["done"].get(h["id"]))
    lines = [f"{START} {data} -->", f"## Lock-in · {logic.routines(cfg)[routine].get('heading', routine)} · {got}/{len(due)}"]
    lines += [f"- {'✓' if rec['done'].get(h['id']) else '·'} {h['label']}" for h in due]
    extra = [h for h in cfg["habits"] if not logic.is_daily(h) and rec["done"].get(h["id"])]
    if extra:
        lines.append("- This week: " + ", ".join(
            h["label"] + (f" ×{rec['done'][h['id']]}" if rec["done"][h["id"]] > 1 else "") for h in extra))
    note = rec["note"].strip()
    if note:
        lines.append("")
        lines.append("**Journal**")
        lines += ["> " + ln.replace("<!--", "<! --") if ln.strip() else ">" for ln in note.splitlines()]
    lines.append(END)
    return "\n".join(lines)


def upsert(text: str, block: str) -> str:
    """Replace the block, or put it right under the note's '# date' title (bots append at the end)."""
    i = text.find(START)
    j = text.find(END, i) if i != -1 else -1
    if i != -1 and j != -1:
        return text[:i] + block + text[j + len(END):]
    m = re.search(r"^# .*\n", text, re.M)
    if not m:
        return block + "\n\n" + text
    rest = text[m.end():].lstrip("\n")
    return text[:m.end()] + "\n" + block + "\n" + ("\n" + rest if rest else "")


def read_day(vault: Path, day: date):
    p = daily_path(vault, day)
    if not p.exists():
        return None
    m = re.search(re.escape(START) + r" (\{.*?\}) -->", p.read_text())
    if not m:
        return None
    try:
        rec = json.loads(m.group(1))
    except ValueError:
        return None
    return normalise(rec)


def normalise(rec) -> dict:
    """A day record from a note or the queue file, made safe to use: notes are edited by hand and by bots."""
    rec = rec if isinstance(rec, dict) else {}
    done = rec.get("done") if isinstance(rec.get("done"), dict) else {}
    clean = {}
    for k, v in done.items():
        if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= 20:
            clean[k] = int(v)
        elif v is True:
            clean[k] = 1
    note, routine = rec.get("note"), rec.get("routine")
    return {"done": clean, "note": note if isinstance(note, str) else "",
            "routine": routine if isinstance(routine, str) else None}


def write_day(vault: Path, cfg: dict, day: date, rec: dict) -> Path:
    p = daily_path(vault, day)
    text, nl = read(p) if p.exists() else (f"# {day.isoformat()}\n\n", "\n")
    atomic_write(p, upsert(text, render_day(cfg, day, rec)), nl)
    return p


def records(vault: Path, a: date, b: date) -> dict:
    out = {}
    for d in logic.days(a, b):
        r = read_day(vault, d)
        if r:
            out[d.isoformat()] = r
    return out
