"""luckyOS: the Harada lock-in checklist, served on the Mac only. The vault is the database."""
import json
import re
import secrets
import os
import subprocess
import sys
import threading
import traceback
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

sys.path.insert(0, str(Path(__file__).parent))
from luckyos import config as C, logic as L, pipeline as PL, tasks as T, vault as V  # noqa: E402
from luckyos.jobs import Jobs, NoPrompt  # noqa: E402
import shutil  # noqa: E402
from luckyos.gitsync import sync  # noqa: E402
from luckyos.fsutil import atomic_write, read  # noqa: E402
from luckyos.store import Store  # noqa: E402

ROOT = Path(__file__).parent
STATIC = ROOT / "static"
VAULT = Path(os.environ.get("LUCKYOS_VAULT", Path.home() / "vault")).expanduser().resolve()   # resolved once, used everywhere
PORT = int(os.environ.get("LUCKYOS_PORT", "6767"))
STATE = Path(os.environ.get("LUCKYOS_STATE", Path.home() / "Library/Application Support/luckyOS/queue.json"))
DELAY = float(os.environ.get("LUCKYOS_DELAY", "60"))
TYPES = {".mp4": "video/mp4", ".html": "text/html; charset=utf-8", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".png": "image/png", ".svg": "image/svg+xml"}

STORE = Store(VAULT, STATE, sync=None if os.environ.get("LUCKYOS_NO_GIT") else sync, delay=DELAY)


HOME_NOTE = os.environ.get("LUCKYOS_HOME_NOTE", "luckyOS/home.md")
ART_DIR = os.environ.get("LUCKYOS_ART_DIR", "luckyOS/art")
HEALTH_NOTE = os.environ.get("LUCKYOS_HEALTH_NOTE", "Health log.md")
AGENTS_NOTE = os.environ.get("LUCKYOS_AGENTS_NOTE", "luckyOS/agents.md")   # the agents' prompts, one ## per kind
JOBS_DIR = os.environ.get("LUCKYOS_JOBS_DIR", "Jobs")                       # where agents write their reports
JOBS = Jobs(VAULT, STATE.parent / "jobs", AGENTS_NOTE, JOBS_DIR,
            os.environ.get("LUCKYOS_CLAUDE") or shutil.which("claude") or "/opt/homebrew/bin/claude")
PAGE_CSP = ("default-src 'self'; script-src 'nonce-{nonce}' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'")
ART_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
# A vault HTML page (a deck, a control center): its own inline script runs, but sandboxed on an opaque origin,
# so it can't call this server's API, read its storage or send anything anywhere (connect-src 'none').
VAULT_PAGE_CSP = ("sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox; default-src 'none'; "
                  "script-src 'unsafe-inline'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
                  "font-src https://fonts.gstatic.com; img-src data: http://localhost:{port} http://127.0.0.1:{port}; connect-src 'none'; form-action 'none'; "
                  "media-src 'self' http://localhost:{port} http://127.0.0.1:{port}; base-uri 'none'; frame-ancestors 'self'")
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


def slug(v: str) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in v.strip().lower()).strip("-")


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
        tabs = []
        for part in r.get("tabs", "").split(";"):   # "Plan=Today.md; Habits=checklist": one deck, several tabs
            label, _, target = part.partition("=")
            if label.strip() and target.strip():
                tabs.append({"id": slug(label), "name": label.strip(), "opens": target.strip()})
        if not tabs:
            tabs = [{"id": slug(name), "name": name, "opens": opens}]
        panels.append({"id": slug(name), "tabs": tabs, "hidden": r.get("show", "").strip().lower() == "hidden",
                       "title": name, "line": r.get("line", ""), "opens": tabs[0]["opens"],
                       "picture": pic, "icon": r.get("icon", ""), "art": c.get("title", ""), "artist": c.get("artist", ""),
                       "focus": focus(c.get("focus", ""))})
    return {"panels": panels}


def art_path(name: str):
    p = (VAULT / ART_DIR / name).resolve()
    if (VAULT / ART_DIR).resolve() in p.parents and p.suffix.lower() in IMAGES and p.is_file():
        return p
    return None


# Videos (edits to review) stay in the movies folder, never in the vault's git: /media/<path under MEDIA_DIR>.
MEDIA_DIR = Path(os.environ.get("LUCKYOS_MEDIA_DIR", Path.home() / "Movies")).expanduser().resolve()
MEDIA = {".mp4", ".jpg", ".jpeg", ".png"}


def media_path(rel: str):
    try:
        p = (MEDIA_DIR / rel).resolve()
    except (OSError, RuntimeError):
        return None
    return p if MEDIA_DIR in p.parents and p.suffix.lower() in MEDIA and p.is_file() else None


def inside(p: Path):
    """p resolved, if it's a file inside the vault (a symlink can't lead out)."""
    try:
        r = p.resolve()
    except (OSError, RuntimeError):
        return None
    return r if VAULT in r.parents and r.is_file() else None


def note_path(rel: str):
    """A vault note from a wikilink target, or None if it isn't one."""
    rel = rel.split("#")[0].split("|")[0].strip()
    if not rel or any(c in rel for c in "*?[]\0"):
        return None
    name = rel if rel.endswith(".md") else rel + ".md"
    p = inside(VAULT / name)
    if p or "/" in rel:
        return p
    hits = []
    for root, dirs, files in os.walk(VAULT):   # a bare name: find it anywhere, like Obsidian does
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))   # skips .git, .obsidian, .trash
        if name in files:
            hits.append(Path(root) / name)
    for h in hits:
        if inside(h):
            return inside(h)
    return None


BACK_BAR = (b'<a href="/#home" target="_self" style="position:fixed;top:14px;left:14px;z-index:999;'
            b'font:600 14px system-ui,sans-serif;color:#051712;background:#EFB94A;border-radius:99px;'
            b'padding:8px 16px;text-decoration:none;box-shadow:0 4px 14px rgba(0,0,0,.4)" id="lkback">&larr; Back to luckyOS</a>'
            b'<script>addEventListener("keydown",e=>{if(e.key=="Escape")location.href=document.getElementById("lkback").href})</script>')


def page_path(rel: str):
    """A vault .html page by its exact path (no searching, no dot folders), or None."""
    rel = rel.strip()
    if not rel.endswith(".html") or any(part.startswith(".") for part in Path(rel).parts) or "\0" in rel:
        return None
    return inside(VAULT / rel)


def rel_of(p: Path) -> str:
    return str(p.resolve().relative_to(VAULT))


def read_note(p: Path) -> dict:
    """Markdown of a vault note without its frontmatter, with queued task ticks applied, for the page."""
    text = STORE.overlay(rel_of(p), read(p)[0])
    return {"md": T.strip_frontmatter(text), "updated": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="minutes")}


def read_pipeline(p: Path) -> dict:
    """A pipeline note as data for the page, with queued changes applied."""
    try:
        d = PL.parse(STORE.overlay(rel_of(p), read(p)[0]))
    except PL.Missing:
        return {"missing": rel_of(p) + " has no ## Leads table"}
    return {**d, "path": rel_of(p), "today": today().isoformat(), "sync": {"pending": STORE.pending(), "last": STORE.last}}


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
    """A change to one day: only the fields sent are changed (two tabs can't undo each other's ticks).
    done = {habit id: new count, 0 = not done}; note and routine are replaced when present."""
    if not isinstance(body, dict):
        raise ValueError("body must be an object")
    d = pick_date(cfg, body.get("date"))
    ids = {h["id"] for h in cfg["habits"]}
    patch = {}
    if "done" in body:
        done = body["done"] if body["done"] is not None else {}
        if not isinstance(done, dict):
            raise ValueError("done must be an object")
        for k, v in done.items():
            if k not in ids:
                raise ValueError(f"unknown habit {k}")
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 20:
                raise ValueError(f"{k} must be 0–20")
        patch["done"] = dict(done)
    if "note" in body:
        patch["note"] = check_text(body["note"] or "", "note", 20000)
    if "routine" in body:
        routine = body["routine"]
        if routine is not None and (not isinstance(routine, str) or routine not in L.routines(cfg)):
            raise ValueError("unknown routine")
        patch["routine"] = None if routine == L.routine_for(cfg, d, None) else routine   # the weekday default isn't stored
    return d, patch


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (datetime.now().strftime("%H:%M:%S"), fmt % args))

    def _local(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("localhost", "127.0.0.1")

    def _send(self, code, body=b"", ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _page(self):
        """index.html with a fresh nonce: only its own script runs (and the pinned diagram library)."""
        nonce = secrets.token_urlsafe(16)
        html = (STATIC / "index.html").read_text().replace("<script>", f'<script nonce="{nonce}">', 1)
        self._send(200, html.encode(), TYPES[".html"], {"Content-Security-Policy": PAGE_CSP.format(nonce=nonce)})

    def _art(self, p: Path):
        """Pictures from the vault: an SVG opened on its own can't run code on this origin."""
        self._send(200, p.read_bytes(), TYPES.get(p.suffix.lower(), "application/octet-stream"), {"Content-Security-Policy": ART_CSP})

    def _media(self, p: Path):
        """A video for review, with byte ranges so the player can seek."""
        size = p.stat().st_size
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if not m or (m.group(1) == "" and m.group(2) == ""):
            return self._send(200, p.read_bytes(), TYPES.get(p.suffix.lower(), "image/jpeg"),
                              {"Accept-Ranges": "bytes", "Content-Security-Policy": ART_CSP})
        a, b = m.groups()
        start = int(a) if a else max(size - int(b), 0)
        end = min(int(b) if a and b else size - 1, size - 1)
        if start > end:
            return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
        with open(p, "rb") as f:
            f.seek(start); body = f.read(end - start + 1)
        self._send(206, body, TYPES.get(p.suffix.lower(), "image/jpeg"),
                   {"Accept-Ranges": "bytes", "Content-Range": f"bytes {start}-{end}/{size}", "Content-Security-Policy": ART_CSP})

    def _same_site(self) -> bool:
        """POSTs only from this page: a foreign Origin or a cross-site fetch is refused."""
        origin = self.headers.get("Origin")
        if origin:
            u = urlparse(origin)
            if u.hostname not in ("localhost", "127.0.0.1") or u.port != self.server.server_address[1]:
                return False
        return (self.headers.get("Sec-Fetch-Site") or "same-origin") in ("same-origin", "none")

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
                return self._page()
            if url.path == "/api/state":
                return self._send(200, state(pick_date(STORE.cfg(), q.get("date", [None])[0])))
            if url.path == "/api/jobs":
                return self._send(200, {"jobs": JOBS.list()})
            if url.path == "/api/home":
                return self._send(200, home())
            if url.path == "/api/note":
                rel = q.get("path", [""])[0]
                p = note_path(rel)
                return self._send(200, read_note(p) if p else {"md": "", "missing": rel})
            if url.path == "/api/pipeline":
                p = note_path(q.get("path", [""])[0])
                return self._send(200, read_pipeline(p) if p else {"missing": q.get("path", [""])[0]})
            if url.path == "/page":
                p = page_path(q.get("path", [""])[0])
                if not p:
                    return self._send(404, {"error": "not found"})
                body = p.read_bytes()
                if q.get("full", [""])[0] == "1":   # opened on its own: a way back to where you came from
                    back = q.get("back", ["home"])[0]
                    back = back if re.fullmatch(r"[a-z0-9-]+(/[a-z0-9-]+){0,2}", back) else "home"
                    bar = BACK_BAR.replace(b"/#home", b"/#" + back.encode())
                    body, n = re.subn(rb"(<body[^>]*>)", lambda m: m.group(1) + bar, body, count=1, flags=re.I)
                    body = body if n else bar + body
                return self._send(200, body, TYPES[".html"], {"Content-Security-Policy": VAULT_PAGE_CSP.format(port=self.server.server_address[1])})
            if url.path.startswith("/media/"):
                p = media_path(unquote(url.path[7:]))
                return self._media(p) if p else self._send(404, {"error": "not found"})
            if url.path.startswith("/art/"):
                p = art_path(unquote(url.path[5:]))
                return self._art(p) if p else self._send(404, {"error": "not found"})
            if url.path in ("/open", "/api/open"):
                return self._send(405, {"error": "use POST"}, headers={"Allow": "POST"})
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def _post(self):
        if not self._local():
            return self._send(403, {"error": "local only"})
        if not self._same_site():
            return self._send(403, {"error": "same site only"})
        path = urlparse(self.path).path
        if path not in ("/api/day", "/api/oneoff", "/api/task", "/api/task/add", "/api/pipeline", "/api/sync", "/api/open", "/api/job", "/api/job/dismiss"):
            return self._send(404, {"error": "not found"})
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._send(415, {"error": "json only"})
        size = self.headers.get("Content-Length")
        if size is None:
            return self._send(411, {"error": "length required"})
        if not size.isdigit():
            return self._send(400, {"error": "bad length"})
        if int(size) > 200_000:
            return self._send(413, {"error": "too big"})
        try:
            body = json.loads(self.rfile.read(int(size)) or b"null")
            if path == "/api/sync":   # also sent by the page when the tab closes
                return self._send(200, STORE.flush())
            if path == "/api/open":
                tgt = body.get("target", "") if isinstance(body, dict) else ""
                p = {"today": V.daily_path(VAULT, today()), "habits": VAULT / C.HABITS_NOTE,
                     "health": VAULT / HEALTH_NOTE, "home": VAULT / HOME_NOTE}.get(tgt)
                if tgt == "note":
                    p = note_path(str(body.get("path", "")))
                if not p:
                    return self._send(404, {"error": "unknown target"})
                threading.Thread(target=STORE.flush, daemon=True).start()   # never git in a request thread
                subprocess.run(["open", "obsidian://open?path=" + quote(str(p))], check=False, timeout=10)
                return self._send(204)
            if path == "/api/job/dismiss":
                try:
                    JOBS.dismiss(str((body or {}).get("id", "")))
                except KeyError:
                    return self._send(404, {"error": "no such job"})
                return self._send(200, {"jobs": JOBS.list()})
            if path == "/api/job":
                return self._job(body)
            if path == "/api/pipeline":
                if not isinstance(body, dict) or not isinstance(body.get("ops"), list) or not 0 < len(body["ops"]) <= 10:
                    raise ValueError("path and 1–10 ops required")
                p = note_path(str(body.get("path", "")))
                if not p:
                    raise ValueError("no such note")
                ops = [PL.check(op) for op in body["ops"]]
                rel = rel_of(p)
                now = STORE.overlay(rel, read(p)[0])
                try:
                    for op in ops:
                        now = PL.apply(now, op)
                except PL.Missing as e:
                    return self._send(409, {"error": f"{e} isn't in the note any more, reload"})
                STORE.add_pipe(rel, ops)
                return self._send(200, read_pipeline(p))
            if path == "/api/task/add":
                if not isinstance(body, dict) or not isinstance(body.get("text"), str) or not isinstance(body.get("heading", ""), str):
                    raise ValueError("path, heading and text required")
                text = " ".join(check_text(body["text"], "task", 1000).split())
                heading = check_text(body.get("heading", ""), "heading", 500).strip()
                if not text:
                    raise ValueError("write the task first")
                p = note_path(str(body.get("path", "")))
                if not p:
                    raise ValueError("no such note")
                rel = rel_of(p)
                now = STORE.overlay(rel, read(p)[0])
                try:
                    if T.add_task(now, heading, text) == now:
                        return self._send(409, {"error": "that task is already there"})
                except T.NoSection:
                    return self._send(409, {"error": "that section changed in the note, reload"})
                STORE.add_task(rel, heading, text, today())
                return self._send(200, {"ok": True, **read_note(p)})
            if path == "/api/task":
                if not isinstance(body, dict) or not isinstance(body.get("text"), str) or not isinstance(body.get("done"), bool):
                    raise ValueError("path, n, text and done required")
                n = body.get("n", -1)
                if isinstance(n, bool) or not isinstance(n, int):
                    raise ValueError("n must be a number")
                p = note_path(str(body.get("path", "")))
                if not p:
                    raise ValueError("no such note")
                rel = rel_of(p)
                try:
                    k = T.locate(STORE.overlay(rel, read(p)[0]), n, check_text(body["text"], "task", 5000))
                except T.TaskMoved:
                    return self._send(409, {"error": "that task changed in the note, reload"})
                STORE.put_task(rel, k, body["text"], body["done"], today())
                return self._send(200, {"ok": True, **read_note(p)})
            if path == "/api/day":
                d, patch = validate_day(STORE.cfg(), body)
                STORE.merge_day(d, patch)
                return self._send(200, state(d))
            if not isinstance(body, dict) or not isinstance(body.get("label"), str) or not isinstance(body.get("done"), bool):
                raise ValueError("label and done required")
            STORE.put_oneoff(check_text(body["label"], "label", 500), body["done"], today())
            return self._send(200, {"ok": True, "oneoffs": STORE.cfg()["oneoffs"]})
        except C.UnknownOneOff as e:
            return self._send(400, {"error": f"unknown one-off {e}"})
        except (ValueError, json.JSONDecodeError) as e:
            return self._send(400, {"error": str(e)})


def _job(self, body):
    """Start an agent: kind task (one `- [ ]` task in a note, checked against the note) or mentoring."""
    if not isinstance(body, dict) or body.get("kind") not in ("task", "mentoring"):
        raise ValueError("kind must be task or mentoring")
    if body["kind"] == "mentoring":
        vals, title, key = {}, "Import the latest mentoring session", "mentoring"
    else:
        n, text = body.get("n", -1), check_text(body.get("text", ""), "task", 5000)
        if isinstance(n, bool) or not isinstance(n, int):
            raise ValueError("n must be a number")
        p = note_path(str(body.get("path", "")))
        if not p:
            raise ValueError("no such note")
        rel = rel_of(p)
        try:
            T.locate(STORE.overlay(rel, read(p)[0]), n, text)
        except T.TaskMoved:
            return self._send(409, {"error": "that task changed in the note, reload"})
        plain = re.sub(r"\*\*|`", "", text)
        vals, title, key = {"path": rel, "n": n, "task": plain, "text": text}, plain[:120], "task:" + rel + ":" + text
    try:
        j = JOBS.start(body["kind"], title, vals, key)
    except FileExistsError:
        return self._send(409, {"error": "Claude is already on it"})
    except NoPrompt as e:
        return self._send(409, {"error": str(e)})
    return self._send(200, {"job": j, "jobs": JOBS.list()})


Handler._job = _job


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
