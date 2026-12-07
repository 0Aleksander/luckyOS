"""luckyOS: the Harada lock-in checklist, served on the Mac only. The vault is the database."""
import json
import re
import os
import subprocess
import sys
import traceback
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

sys.path.insert(0, str(Path(__file__).parent))
from luckyos import config as C, logic as L, vault as V  # noqa: E402
from luckyos.gitsync import sync  # noqa: E402
from luckyos.fsutil import atomic_write, read  # noqa: E402
from luckyos.store import Store  # noqa: E402

ROOT = Path(__file__).parent
STATIC = ROOT / "static"
VAULT = Path(os.environ.get("LUCKYOS_VAULT", Path.home() / "vault")).expanduser()
PORT = int(os.environ.get("LUCKYOS_PORT", "6767"))
STATE = Path(os.environ.get("LUCKYOS_STATE", Path.home() / "Library/Application Support/luckyOS/queue.json"))
DELAY = float(os.environ.get("LUCKYOS_DELAY", "60"))
TYPES = {".html": "text/html; charset=utf-8", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".png": "image/png", ".svg": "image/svg+xml"}

STORE = Store(VAULT, STATE, sync=None if os.environ.get("LUCKYOS_NO_GIT") else sync, delay=DELAY)


HOME_NOTE = os.environ.get("LUCKYOS_HOME_NOTE", "luckyOS/home.md")
ART_DIR = os.environ.get("LUCKYOS_ART_DIR", "luckyOS/art")
HEALTH_NOTE = os.environ.get("LUCKYOS_HEALTH_NOTE", "Health log.md")
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".svg"}


def md_table(text: str, heading: str) -> list:
    """Rows of the first markdown table under a '## heading', as dicts keyed by lowercased header."""
    rows, inside, head = [], False, None
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().lower() == heading.lower()
            continue
        if not inside or not line.startswith("|"):
            if inside and head and not line.strip():
                break
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if head is None:
            head = [c.lower() for c in cells]
        elif not set("".join(cells)) <= set("-: "):
            rows.append(dict(zip(head, cells)))
    return rows


def focus(v: str) -> str:
    """Where a picture is anchored when cropped, e.g. "50% 60%". Anything else = centre."""
    v = v.strip()
    return v if re.fullmatch(r"\d{1,3}% \d{1,3}%", v) else "50% 50%"


def home() -> dict:
    """The panels and picture credits from the vault home note."""
    p = VAULT / HOME_NOTE
    if not p.is_file():
        return {"panels": [], "missing": HOME_NOTE}
    text = p.read_text()
    credits = {r.get("picture", ""): r for r in md_table(text, "Pictures")}
    panels = []
    for r in md_table(text, "Panels"):
        name, opens, pic = r.get("panel", ""), r.get("opens", ""), r.get("picture", "")
        if not name:
            continue
        c = credits.get(pic, {})
        panels.append({"id": "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-"),
                       "title": name, "line": r.get("line", ""), "opens": opens,
                       "picture": pic, "icon": r.get("icon", ""), "art": c.get("title", ""), "artist": c.get("artist", ""),
                       "focus": focus(c.get("focus", ""))})
    return {"panels": panels}


def art_path(name: str):
    p = (VAULT / ART_DIR / name).resolve()
    if (VAULT / ART_DIR).resolve() in p.parents and p.suffix.lower() in IMAGES and p.is_file():
        return p
    return None


def note_path(rel: str):
    """A vault note from a wikilink target, or None if it isn't one (no escaping the vault)."""
    rel = rel.split("#")[0].split("|")[0].strip()
    if not rel:
        return None
    p = (VAULT / (rel if rel.endswith(".md") else rel + ".md")).resolve()
    if VAULT.resolve() in p.parents and p.is_file():
        return p
    hits = sorted(VAULT.rglob(Path(rel).name + ".md")) if "/" not in rel else []
    return hits[0] if hits else None


def read_note(p: Path) -> dict:
    """Markdown of a vault note without its frontmatter, for the page to render."""
    text = p.read_text()
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            text = text[end + 4:].lstrip("\n")
    return {"md": text, "updated": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="minutes")}


TASK = re.compile(r"^(\s*[-*] )\[( |x|X)\] (.*?)(?: ✅ \d{4}-\d{2}-\d{2})?\s*$")


def tick_task(p: Path, text: str, done: bool) -> bool:
    """Flip one `- [ ]` line in a vault note, found by its text (not its line number, so edits elsewhere are safe)."""
    body, nl = read(p)
    lines = body.split("\n")
    for i, line in enumerate(lines):
        m = TASK.match(line)
        if m and m.group(3).strip() == text.strip():
            lines[i] = f"{m.group(1)}[x] {m.group(3)} ✅ {today().isoformat()}" if done else f"{m.group(1)}[ ] {m.group(3)}"
            atomic_write(p, "\n".join(lines), nl)
            return True
    return False


def today() -> date:
    return V.checkin_date(datetime.now())


def lowest(cfg) -> date:
    return min(L.D(cfg["start"]), today() - timedelta(days=7))


def pick_date(cfg, s) -> date:
    """A date the page may edit: from season start (or 7 days back, if earlier) up to today."""
    try:
        d = L.D(s) if s else today()
    except (TypeError, ValueError):
        raise ValueError("bad date")
    if not lowest(cfg) <= d <= today():
        raise ValueError("date out of range")
    return d


def state(d: date) -> dict:
    cfg = STORE.cfg()
    t = today()
    rec = STORE.day(d)
    routine = L.routine_for(cfg, d, rec)
    done = rec.get("done") or {}
    due = L.daily_due(cfg, d, routine)
    groups = [{"when": k, "label": lab,
               "items": [{"id": h["id"], "label": h["label"], "area": h.get("area", ""),
                          "done": bool(done.get(h["id"]))} for h in due if h.get("when", "day") == k]}
              for k, lab in L.WHEN]
    month_start = L.period({"kind": "monthly"}, d)[0]
    recs = STORE.records(min(L.D(cfg["start"]), month_start, d - timedelta(days=6)), t)

    def period_items(kinds, parked=False):
        out = []
        for h in cfg["habits"]:
            if L.is_daily(h) or bool(h.get("parked")) != parked or h.get("kind") not in kinds:
                continue
            a, b = L.period(h, d)
            out.append({"id": h["id"], "label": h["label"], "area": h.get("area", ""), "kind": h["kind"],
                        "sum": L.count(recs, h["id"], a, b),
                        "target": h.get("n", 1) if parked else L.target(cfg, h, a, b),
                        "mine": int(done.get(h["id"], 0) or 0), "until": b.isoformat()})
        return out

    wa, wb = L.period({"kind": "weekly"}, d)
    season = L.season(cfg, STORE.records(L.D(cfg["start"]), t), t)
    return {
        "date": d.isoformat(), "today": t.isoformat(), "label": d.strftime("%A %-d %B"),
        "min": lowest(cfg).isoformat(),
        "routine": routine, "auto_routine": L.routine_for(cfg, d, None), "note": rec.get("note") or "",
        "routines": [{"id": k, **{f: v.get(f, "") for f in ("label", "short", "journal", "note")}}
                     for k, v in L.routines(cfg).items()],
        "done": done,
        "groups": [g for g in groups if g["items"]],
        "week": {"from": wa.isoformat(), "to": wb.isoformat(),
                 "weekly": period_items(("weekly",)), "monthly": period_items(("monthly",)),
                 "parked": period_items(("weekly", "monthly"), parked=True),
                 "parked_label": str(cfg.get("parked_label") or "Parked")},
        "oneoffs": cfg["oneoffs"],
        "season": {**season, "start": cfg["start"], "end": cfg["end"], "target": round(cfg.get("target", .8) * 100),
                   "day": max(0, (t - L.D(cfg["start"])).days + 1),
                   "days": (L.D(cfg["end"]) - L.D(cfg["start"])).days + 1},
        "sync": {"pending": STORE.pending(), "last": STORE.last},
    }


def check_text(s: str, what: str, limit: int) -> str:
    """No lone surrogates or control characters (they can't be written to a note), within a length limit."""
    if not isinstance(s, str) or len(s) > limit:
        raise ValueError(f"{what} must be text under {limit} characters")
    if any(0xD800 <= ord(c) <= 0xDFFF or (ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in s):
        raise ValueError(f"{what} has characters that can't be saved")
    return s


def validate_day(cfg, body) -> tuple:
    if not isinstance(body, dict):
        raise ValueError("body must be an object")
    d = pick_date(cfg, body.get("date"))
    ids = {h["id"] for h in cfg["habits"]}
    done = body.get("done") or {}
    if not isinstance(done, dict):
        raise ValueError("done must be an object")
    clean = {}
    for k, v in done.items():
        if k not in ids:
            raise ValueError(f"unknown habit {k}")
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 20:
            raise ValueError(f"{k} must be 0–20")
        if v:
            clean[k] = v
    note = check_text(body.get("note") or "", "note", 20000)
    routine = body.get("routine")
    if routine is not None and (not isinstance(routine, str) or routine not in L.routines(cfg)):
        raise ValueError("unknown routine")
    if routine == L.routine_for(cfg, d, None):
        routine = None   # same as the weekday default: no override stored
    return d, {"done": clean, "note": note, "routine": routine}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (datetime.now().strftime("%H:%M:%S"), fmt % args))

    def _local(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("localhost", "127.0.0.1")

    def _send(self, code, body=b"", ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, p: Path):
        self._send(200, p.read_bytes(), TYPES.get(p.suffix, "application/octet-stream"))

    def do_GET(self):
        self._safe(self._get)

    def do_POST(self):
        self._safe(self._post)

    def _safe(self, fn):
        """Any error becomes a JSON answer (and a log line), never a dropped connection."""
        try:
            fn()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._send(500, {"error": f"{type(e).__name__}: {e}"})
            except OSError:
                pass

    def _get(self):
        if not self._local():
            return self._send(403, {"error": "local only"})
        url = urlparse(self.path)
        q = parse_qs(url.query)
        try:
            if url.path == "/":
                return self._file(STATIC / "index.html")
            if url.path == "/api/state":
                return self._send(200, state(pick_date(STORE.cfg(), q.get("date", [None])[0])))
            if url.path == "/api/home":
                return self._send(200, home())
            if url.path == "/api/note":
                rel = q.get("path", [""])[0]
                p = note_path(rel)
                return self._send(200, read_note(p) if p else {"md": "", "missing": rel})
            if url.path.startswith("/art/"):
                p = art_path(unquote(url.path[5:]))
                return self._file(p) if p else self._send(404, {"error": "not found"})
            if url.path == "/open":
                tgt = q.get("target", [""])[0]
                p = {"today": V.daily_path(VAULT, today()), "habits": VAULT / C.HABITS_NOTE,
                     "health": VAULT / HEALTH_NOTE, "home": VAULT / HOME_NOTE}.get(tgt)
                if tgt == "note":
                    p = note_path(q.get("path", [""])[0])
                if not p:
                    return self._send(404, {"error": "unknown target"})
                STORE.flush()
                subprocess.run(["open", "obsidian://open?path=" + quote(str(p))], check=False)
                return self._send(204)
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def _post(self):
        if not self._local():
            return self._send(403, {"error": "local only"})
        path = urlparse(self.path).path
        if path == "/api/sync":   # also sent by the page when the tab closes
            return self._send(200, STORE.flush())
        if path not in ("/api/day", "/api/oneoff", "/api/task"):
            return self._send(404, {"error": "not found"})
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._send(415, {"error": "json only"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 200_000)) or b"null")
            if path == "/api/task":
                if not isinstance(body, dict) or not isinstance(body.get("text"), str) or not isinstance(body.get("done"), bool):
                    raise ValueError("path, text and done required")
                p = note_path(str(body.get("path", "")))
                if not p:
                    raise ValueError("no such note")
                if os.environ.get("LUCKYOS_NO_GIT"):
                    found = tick_task(p, body["text"], body["done"])
                    res = {}
                else:
                    hit = []
                    res = sync(VAULT, lambda: (hit.append(tick_task(p, body["text"], body["done"])), [p])[1],
                               f"luckyOS: {'done' if body['done'] else 'reopened'} in {p.stem}")
                    found = bool(hit and hit[0])
                if not found:
                    raise ValueError("task not found in the note")
                return self._send(200, {"ok": True, **read_note(p), **res})
            if path == "/api/day":
                d, rec = validate_day(STORE.cfg(), body)
                STORE.put_day(d, rec)
                return self._send(200, state(d))
            if not isinstance(body, dict) or not isinstance(body.get("label"), str) or not isinstance(body.get("done"), bool):
                raise ValueError("label and done required")
            STORE.put_oneoff(check_text(body["label"], "label", 500), body["done"], today())
            return self._send(200, {"ok": True, "oneoffs": STORE.cfg()["oneoffs"]})
        except C.UnknownOneOff as e:
            return self._send(400, {"error": f"unknown one-off {e}"})
        except (ValueError, json.JSONDecodeError) as e:
            return self._send(400, {"error": str(e)})


def make_server(port: int = PORT):
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))   # launchd stop → flush in finally
    if STORE.pending():
        STORE.flush()   # leftovers from before a crash or restart
    httpd = make_server()
    print(f"luckyOS on http://localhost:{httpd.server_address[1]}  vault={VAULT}", flush=True)
    try:
        httpd.serve_forever()
    finally:
        STORE.flush()
