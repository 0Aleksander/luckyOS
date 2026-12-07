"""Harada checklist logic: routines, what's due, score, never miss twice. Pure functions.

records: {"YYYY-MM-DD": {"done": {habit_id: count}, "note": str, "routine": a key of cfg["routines"] or None}}
The day types (routines) and their words live in the vault habits note, never in code.
"""
from datetime import date, timedelta

WHEN = (("morning", "Morning"), ("day", "During the day"), ("evening", "Evening"))


def D(s) -> date:
    return s if isinstance(s, date) else date.fromisoformat(s)


def days(a: date, b: date):
    while a <= b:
        yield a
        a += timedelta(days=1)


def routines(cfg: dict) -> dict:
    rs = cfg.get("routines")
    if not rs:
        raise ValueError("no routines in the habits note")
    return rs


def routine_for(cfg: dict, day: date, rec) -> str:
    """The stored override, else the routine whose default weekdays include this day, else the first one."""
    rs = routines(cfg)
    r = (rec or {}).get("routine")
    if r in rs:
        return r
    for k, v in rs.items():
        if day.weekday() in v.get("days", []):
            return k
    return next(iter(rs))


def is_daily(h) -> bool:
    return h.get("kind", "daily") == "daily"


def scored(cfg):
    return [h for h in cfg["habits"] if not h.get("parked")]


def daily_due(cfg: dict, day: date, routine: str) -> list:
    return [h for h in scored(cfg) if is_daily(h)
            and h.get("routine", "both") in (routine, "both")
            and ("days" not in h or day.weekday() in h["days"])]


def period(h, day: date):
    if h.get("kind") == "monthly":
        a = day.replace(day=1)
        b = (a.replace(year=a.year + 1, month=1) if a.month == 12 else a.replace(month=a.month + 1)) - timedelta(days=1)
        return a, b
    a = day - timedelta(days=day.weekday())
    return a, a + timedelta(days=6)


def val(records, d: date, hid: str) -> int:
    return int(((records.get(d.isoformat()) or {}).get("done") or {}).get(hid, 0) or 0)


def count(records, hid, a: date, b: date) -> int:
    return sum(val(records, d, hid) for d in days(a, b))


def target(cfg, h, a: date, b: date) -> int:
    """n per period, prorated (rounded) when the season starts or ends mid-period.
    0 = this period isn't counted (the season covers too little of it)."""
    s, e = max(a, D(cfg["start"])), min(b, D(cfg["end"]))
    if s > e:
        return 0
    full, part = (b - a).days + 1, (e - s).days + 1
    return int(h.get("n", 1) * part / full + 0.5)


def season(cfg: dict, records: dict, today: date) -> dict:
    start, end = D(cfg["start"]), D(cfg["end"])
    last = min(today, end)
    out = {"score": None, "got": 0, "exp": 0, "breaks": [], "warnings": [], "missed_weeks": [], "strip": []}
    if today < start:
        return out
    got = exp = 0
    last_seen = {}   # habit id -> (missed_in_a_row)
    for d in days(start, last):
        rec = records.get(d.isoformat())
        due = daily_due(cfg, d, routine_for(cfg, d, rec))
        dg = de = 0
        for h in due:
            v = val(records, d, h["id"]) > 0
            if d < today or v:
                de += 1; dg += v
            if d < today:
                run = 0 if v else last_seen.get(h["id"], 0) + 1
                last_seen[h["id"]] = run
                if run == 2:
                    out["breaks"].append({"id": h["id"], "label": h["label"], "date": d.isoformat()})
        got += dg; exp += de
        out["strip"].append({"date": d.isoformat(), "got": dg, "due": len(due),
                             "routine": routine_for(cfg, d, rec)})
    if start <= today <= end:
        rec = records.get(today.isoformat())
        for h in daily_due(cfg, today, routine_for(cfg, today, rec)):
            if last_seen.get(h["id"], 0) >= 1 and not val(records, today, h["id"]):
                out["warnings"].append({"id": h["id"], "label": h["label"], "why": "missed last time"})
    for h in scored(cfg):
        if is_daily(h):
            continue
        a, b = period(h, start)
        prev_short = False
        while a <= last:
            t, s = target(cfg, h, a, b), count(records, h["id"], max(a, start), min(b, end))
            if not t:
                a, b = period(h, b + timedelta(days=1))
                continue
            over = min(b, end) < today
            if over or s >= t:
                exp += t; got += min(s, t)
            if over and s < t:
                out["missed_weeks"].append({"id": h["id"], "label": h["label"], "from": a.isoformat()})
            if not over and prev_short and s < t:
                out["warnings"].append({"id": h["id"], "label": h["label"], "why": "short last " + ("month" if h.get("kind") == "monthly" else "week")})
            prev_short = over and s < t
            a, b = period(h, b + timedelta(days=1))
    out["got"], out["exp"] = got, exp
    out["score"] = round(100 * got / exp) if exp else None
    out["strip"] = out["strip"][-14:]
    return out
