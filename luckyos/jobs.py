"""Agent jobs: hand a task to Claude Code from the page, headless, and see what came back.

Fixed verbs only (no "run this command"): each kind has its own prompt, written in a vault note, and one
tool allowlist, kept here in code so a note edit can't widen it. Sending mail, paying, posting and deleting are
never on the list: the agent drafts, the person sends. The agent writes a report into the vault
(JOBS_DIR/<id>.md, front matter `status: done | needs-you | failed`); luckyOS only tracks the process.
"""
import json
import os
import re
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from .fsutil import atomic_write

KINDS = ("task", "mentoring")
TIMEOUT = 30 * 60

READ = ["Read", "Glob", "Grep", "LS"]
WRITE = ["Write", "Edit", "MultiEdit"]
GIT = ["Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)", "Bash(git add:*)", "Bash(git commit:*)", "Bash(date:*)", "Bash(ls:*)"]
WISPR = ["mcp__wispr-flow__search_meetings", "mcp__wispr-flow__get_meeting", "mcp__wispr-flow__list_folder_meetings",
         "mcp__wispr-flow__list_folders", "mcp__wispr-flow__search_calendar_events"]
GMAIL = ["mcp__claude_ai_Gmail__search_threads", "mcp__claude_ai_Gmail__get_thread", "mcp__claude_ai_Gmail__get_message",
         "mcp__claude_ai_Gmail__create_draft", "mcp__claude_ai_Gmail__list_drafts", "mcp__claude_ai_Gmail__get_draft"]
CAL = ["mcp__claude_ai_Google_Calendar__list_events", "mcp__claude_ai_Google_Calendar__search_events"]
TODOIST = ["mcp__todoist__find-tasks", "mcp__todoist__find-projects", "mcp__todoist__add-tasks"]
TOOLS = {"task": READ + WRITE + GIT + WISPR + GMAIL + CAL + TODOIST + ["WebSearch", "WebFetch"],
         "mentoring": READ + WRITE + GIT + WISPR}
NEVER = ["mcp__claude_ai_Gmail__send_message", "mcp__claude_ai_Gmail__reply", "mcp__claude_ai_Gmail__forward",
         "mcp__claude_ai_Gmail__trash_message", "mcp__claude_ai_Gmail__trash_thread", "mcp__claude_ai_Gmail__delete_draft",
         "mcp__claude_ai_Google_Calendar__delete_event", "Bash(git push:*)", "Bash(rm:*)"]


class NoPrompt(LookupError):
    """The agents note has no prompt for this kind."""


def prompts(text: str) -> dict:
    """`## kind` sections of the agents note, each holding one ``` fenced prompt."""
    out, kind, buf, fence = {}, None, [], False
    for line in text.splitlines():
        if line.startswith("```"):
            if fence and kind:
                out[kind] = "\n".join(buf).strip()
            fence, buf = not fence, []
            continue
        if fence:
            buf.append(line)
        elif line.startswith("## "):
            kind = line[3:].strip().lower()
    return out


def fill(tpl: str, values: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), tpl)


def front(text: str) -> dict:
    """Flat `key: value` front matter."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}
    out = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        k, _, v = line.partition(":")
        if k.strip():
            out[k.strip()] = v.strip().strip('"')
    return out


def alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


class Jobs:
    def __init__(self, vault: Path, state_dir: Path, agents_note: str, jobs_dir: str, claude: str = "claude"):
        self.vault, self.dir, self.note, self.jobs_dir, self.claude = vault, state_dir, agents_note, jobs_dir, claude
        self.file = state_dir / "jobs.json"
        self.lock = threading.Lock()
        self.jobs = {}
        if self.file.exists():
            try:
                self.jobs = {j["id"]: j for j in json.loads(self.file.read_text())}
            except (ValueError, KeyError, TypeError):
                self.jobs = {}
        for j in self.jobs.values():   # luckyOS restarted while a job ran
            if j["status"] == "running" and not alive(j.get("pid")):
                self._finish(j, None)

    def _save(self):
        atomic_write(self.file, json.dumps(sorted(self.jobs.values(), key=lambda j: j["started"]), ensure_ascii=False, indent=1))

    def list(self) -> list:
        with self.lock:
            for j in self.jobs.values():
                if j["status"] == "running" and not alive(j.get("pid")) and j.get("watched") is None:
                    self._finish(j, None)
            js = [dict(j) for j in self.jobs.values() if not j.get("dismissed")]
        for j in js:
            j["report_md"] = self.report(j)
        return sorted(js, key=lambda j: j["started"], reverse=True)[:30]

    def report(self, j) -> str:
        p = self.vault / j["report"]
        if not p.is_file():
            return ""
        t = p.read_text()
        lines = t.split("\n")
        if lines and lines[0].strip() == "---":   # body only
            for i in range(1, len(lines)):
                if lines[i].strip() == "---":
                    return "\n".join(lines[i + 1:]).strip()
        return t.strip()

    def busy(self, key: str):
        with self.lock:
            return next((j for j in self.jobs.values() if j.get("key") == key and j["status"] == "running"), None)

    def start(self, kind: str, title: str, values: dict, key: str) -> dict:
        if kind not in KINDS:
            raise ValueError("unknown kind")
        if self.busy(key):
            raise FileExistsError("already running")
        np = self.vault / self.note
        tpl = prompts(np.read_text()).get(kind) if np.is_file() else None
        if not tpl:
            raise NoPrompt(f"no ## {kind} prompt in {self.note}")
        now = datetime.now()
        jid = now.strftime("%Y-%m-%d-%H%M%S") + "-" + kind
        report = f"{self.jobs_dir}/{jid}.md"
        prompt = fill(tpl, {**values, "report": report, "today": now.date().isoformat(), "job": jid})
        self.dir.mkdir(parents=True, exist_ok=True)
        log = self.dir / f"{jid}.log"
        argv = [self.claude, "-p", prompt, "--output-format", "json",
                "--allowedTools", ",".join(TOOLS[kind]), "--disallowedTools", ",".join(NEVER)]
        out = open(log, "wb")
        proc = subprocess.Popen(argv, cwd=self.vault, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True)
        out.close()
        j = {"id": jid, "kind": kind, "title": title, "status": "running", "started": now.isoformat(timespec="seconds"),
             "finished": None, "pid": proc.pid, "report": report, "log": str(log), "key": key,
             "source": {k: values[k] for k in ("path", "n", "task", "text") if k in values}, "watched": True}
        with self.lock:
            self.jobs[jid] = j
            self._save()
        threading.Thread(target=self._watch, args=(jid, proc), daemon=True).start()
        return dict(j)

    def _watch(self, jid, proc):
        try:
            code = proc.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                pass
            code = "timeout"
        with self.lock:
            j = self.jobs.get(jid)
            if j:
                self._finish(j, code)

    def _finish(self, j, code):
        """Status from the agent's report; no report = failed, with the end of the log as the reason."""
        p = self.vault / j["report"]
        st = front(p.read_text()).get("status", "") if p.is_file() else ""
        j["status"] = st if st in ("done", "needs-you", "failed") else "failed"
        j["finished"] = datetime.now().isoformat(timespec="seconds")
        j["watched"] = None
        if j["status"] == "failed" and not p.is_file():
            j["error"] = "timed out after 30 min" if code == "timeout" else self._why(j)
        self._save()

    @staticmethod
    def _why(j) -> str:
        try:
            raw = Path(j["log"]).read_text(errors="replace").strip()
        except OSError:
            return "no log"
        try:
            d = json.loads(raw.splitlines()[-1])
            return str(d.get("result") or d.get("error") or d.get("subtype") or "no report")[:400]
        except (ValueError, IndexError, AttributeError):
            return raw[-400:] or "the agent wrote nothing"

    def dismiss(self, jid: str):
        with self.lock:
            j = self.jobs.get(jid)
            if not j:
                raise KeyError(jid)
            if j["status"] == "running":
                raise ValueError("still running")
            j["dismissed"] = True
            self._save()
