"""A sales pipeline kept as markdown tables in one vault note (the CRM lives in the vault, not here).

The note has `## Leads` (one row per lead), `## Log` (one row per message or event), and optionally
`## Coming up`, `## Cold mail`, `## Plan`, `## Pages`. The page reads all of it and changes it only
through `apply()`, with three kinds of change, each idempotent so a save can be replayed safely:
  stage  set a lead's Stage
  next   set a lead's Next and Due
  log    add a Log row (skipped if that exact row is already there)
"""
import re
from datetime import date

STAGES = ("todo", "sent", "talking", "meeting", "audit", "signed", "closed")
WHO = ("me", "them", "note")
LEAD_COLS = ("id", "name", "org", "stage", "next", "due", "contact", "channel", "note")
LOG_COLS = ("date", "lead", "who", "what")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class Missing(LookupError):
    """The table or the lead the page changed isn't in the note any more."""


def _cells(line: str) -> list:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _is_rule(cells) -> bool:
    return bool(cells) and set("".join(cells)) <= set("-: ")


def table(text: str, heading: str):
    """(header, rows, [line index of each row], index of the header line) for the first table under '## heading'.
    Rows are dicts keyed by lowercased header. None if the section or its table isn't there."""
    lines, inside, head, rows, at, hline = text.split("\n"), False, None, [], [], None
    for i, line in enumerate(lines):
        if line.startswith("## "):
            if inside and head:
                break
            inside = line[3:].strip().lower() == heading.lower()
            continue
        if not inside:
            continue
        if not line.startswith("|"):
            if head and line.strip():
                break
            continue
        cells = _cells(line)
        if head is None:
            head, hline = [c.lower() for c in cells], i
        elif not _is_rule(cells):
            rows.append(dict(zip(head, cells + [""] * (len(head) - len(cells)))))
            at.append(i)
    return (head, rows, at, hline) if head else None


def parse(text: str) -> dict:
    """Everything the page shows. Last contact per lead comes from the Log."""
    t = table(text, "Leads")
    if not t:
        raise Missing("Leads")
    leads = [r for r in t[1] if r.get("id")]
    lg = table(text, "Log")
    log = [r for r in (lg[1] if lg else []) if DATE.fullmatch(r.get("date", ""))]
    last = {}
    for r in log:
        if r.get("who") in ("me", "them") and r["date"] > last.get(r["lead"], ""):
            last[r["lead"]] = r["date"]
    for r in leads:
        r["stage"] = r.get("stage", "").lower() if r.get("stage", "").lower() in STAGES else "todo"
        r["last"] = last.get(r["id"]) or None
    rest = {k: (table(text, h) or (None, []))[1] for k, h in
            (("events", "Coming up"), ("cold", "Cold mail"), ("plan", "Plan"), ("pages", "Pages"))}
    return {"leads": leads, "log": log, "stages": list(STAGES), **rest}


def clean(v, what: str, limit: int = 400) -> str:
    """One table cell: one line, no pipe, within a limit."""
    if not isinstance(v, str) or len(v) > limit:
        raise ValueError(f"{what} must be text under {limit} characters")
    v = " ".join(v.replace("|", "/").split())
    if any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in v):
        raise ValueError(f"{what} has characters that can't be saved")
    return v


def check(op) -> dict:
    """A change from the page, validated and normalised (raises ValueError)."""
    if not isinstance(op, dict) or op.get("kind") not in ("stage", "next", "log"):
        raise ValueError("kind must be stage, next or log")
    lead = op.get("lead")
    if not isinstance(lead, str) or not re.fullmatch(r"[a-z0-9-]{1,40}", lead):
        raise ValueError("bad lead id")
    k = op["kind"]
    if k == "stage":
        if op.get("stage") not in STAGES:
            raise ValueError("unknown stage")
        return {"kind": k, "lead": lead, "stage": op["stage"]}
    if k == "next":
        return {"kind": k, "lead": lead, "next": clean(op.get("next", ""), "next"), "due": clean(op.get("due", ""), "due", 60)}
    if op.get("who") not in WHO:
        raise ValueError("who must be me, them or note")
    d = op.get("date")
    if not isinstance(d, str) or not DATE.fullmatch(d):
        raise ValueError("bad date")
    date.fromisoformat(d)
    what = clean(op.get("what", ""), "what", 600)
    if not what:
        raise ValueError("write something first")
    return {"kind": k, "lead": lead, "date": d, "who": op["who"], "what": what}


def _row(head, values: dict) -> str:
    return "| " + " | ".join(values.get(h, "") for h in head) + " |"


def apply(text: str, op: dict) -> str:
    """The note with one change made. Unchanged if it's already there."""
    lines = text.split("\n")
    if op["kind"] in ("stage", "next"):
        t = table(text, "Leads")
        if not t:
            raise Missing("Leads")
        head, rows, at, _ = t
        hit = [i for r, i in zip(rows, at) if r.get("id") == op["lead"]]
        if len(hit) != 1:
            raise Missing(op["lead"])
        cells = _cells(lines[hit[0]])
        cells += [""] * (len(head) - len(cells))
        row = dict(zip(head, cells))
        row.update({"stage": op["stage"]} if op["kind"] == "stage" else {"next": op["next"], "due": op["due"]})
        lines[hit[0]] = _row(head, row)
        return "\n".join(lines)
    t = table(text, "Log")
    if not t:
        raise Missing("Log")
    head, rows, at, hline = t
    want = {"date": op["date"], "lead": op["lead"], "who": op["who"], "what": op["what"]}
    if any(all(r.get(k, "") == v for k, v in want.items()) for r in rows):
        return text
    lines.insert((at[-1] if at else hline + 1) + 1, _row(head, want))
    return "\n".join(lines)


def apply_all(text: str, ops) -> str:
    for op in ops:
        try:
            text = apply(text, op)
        except Missing:
            pass   # the lead or table was edited away meanwhile: the note wins
    return text
