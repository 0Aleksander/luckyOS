# luckyOS

A personal home screen for your Mac, on top of an Obsidian vault. Open **http://localhost:6767**: a cover flow of painted panels, one per part of life, with a dock, a clock and a `/` palette. One panel is a Harada-style lock-in checklist (Today, This week, One-offs, Season); a panel whose Opens is `pipeline:<note>` is a small CRM (Today, Pipeline board, Cold mail, Plan) drawn from that note's `## Leads` and `## Log` tables, with Done, snooze, stage, next step and log entries written back to the note; every other panel shows a vault note, read live. `- [ ]` checklists in a note become tickable rows that write back to the note.

**No personal data lives in this repo.** Panels, pictures, words and the habit list are notes in your vault. The vault is the only database: every save (habit ticks, one-offs, `- [ ]` task ticks in any note) goes to a local queue first, then gets written, committed and pushed after a quiet minute. The queue is kept until the push succeeds.

Git is careful with your vault: it never stashes, resets or overwrites edits you haven't committed. If a note it needs to write has unsaved edits, those get their own commit first. If you're offline, it commits locally and pushes later.

```
make test      # run the tests
make install   # (re)install the background service; starts at login
make restart   # restart after changing code
make logs      # see what it's doing
make stop      # turn it off
```

## Agents

Every open `- [ ]` task in a note panel has a **Hand to Claude** button (press twice: the second press confirms). luckyOS starts Claude Code headless in the vault with that task, and the **Agents** chip (bottom right) shows it working, then **Needs you** or **Done** with the agent's report and the verbs: **Tick the task**, **Open report**, **Open note**, **Clear**. The drawer (and the `/` palette) also has **Import the latest mentoring session**: Wispr Flow transcript → recap → deliverables as tasks.

Prompts are a vault note (`AGENTS_NOTE`, one `##` per kind with a fenced prompt), so you change what agents do in Obsidian. The tool allowlist is in `luckyos/jobs.py` and can't be widened from the note: read and edit the vault, local commits, meetings, mail search and **drafts**, calendar read, add tasks. Send, reply, forward, delete, `git push` and `rm` are blocked: the agent drafts, you send. Each agent writes its report to `JOBS_DIR/<id>.md` (front matter `status: done | needs-you | failed`); process state and logs stay in `~/Library/Application Support/luckyOS/jobs/`. A task ticked from the page also gets one `Done:` line in that day's daily note.

## Setup

### Decks, tabs and hidden panels

The home note's `## Panels` table can have a **Tabs** column (`Plan=Today.md; Habits=checklist`: one deck, several tabs, the first opens first) and a **Show** column (`hidden` = not in the cover flow or dock, still opens from the `/` palette). Every deck tab is in the palette too. Keep the dock to a handful of decks and put the rest in tabs.

Put your own paths in `local.mk` (ignored by git), for example:

```
VAULT       := /Users/you/Obsidian/my-vault
HOME_NOTE   := luckyOS/home.md      # table of panels: Panel | Line | Picture | Opens
HABITS_NOTE := luckyOS/habits.md    # JSON block of habits + a checklist of one-offs
ART_DIR     := luckyOS/art          # the paintings
HEALTH_NOTE := Health log.md
DAILY_DIR   := Daily                 # where the daily notes live
AGENTS_NOTE := luckyOS/agents.md     # the agents' prompts
JOBS_DIR    := Jobs                  # where agents write reports
```

Then `make install`. The same settings work as environment variables:

| Variable | Default | What |
| --- | --- | --- |
| `LUCKYOS_VAULT` | `~/vault` | the vault (a git repo) |
| `LUCKYOS_HOME_NOTE` | `luckyOS/home.md` | panels and pictures |
| `LUCKYOS_HABITS_NOTE` | `luckyOS/habits.md` | habits and one-offs |
| `LUCKYOS_ART_DIR` | `luckyOS/art` | paintings |
| `LUCKYOS_HEALTH_NOTE` | `Health log.md` | opened from the palette |
| `LUCKYOS_DAILY_DIR` | `Daily` | daily notes folder |
| `LUCKYOS_AGENTS_NOTE` | `luckyOS/agents.md` | agent prompts, one `##` per kind |
| `LUCKYOS_JOBS_DIR` | `Jobs` | agent reports |
| `LUCKYOS_CLAUDE` | `claude` on PATH | the Claude Code binary |
| `LUCKYOS_PORT` | `6767` | port, on 127.0.0.1 only |
| `LUCKYOS_DELAY` | `60` | seconds of quiet before commit + push |
| `LUCKYOS_STATE` | `~/Library/Application Support/luckyOS/queue.json` | the save queue |
| `LUCKYOS_NO_GIT` | unset | set to anything: write notes, never commit or push |

`make test` includes a privacy check: put words that must never be committed, one per line, in `local.denylist` (git-ignored).

MIT licence.

## Code

`server.py` (web + API, localhost only), `luckyos/logic.py` (routines, score, never miss twice), `luckyos/config.py` (habit note), `luckyos/vault.py` (daily-note blocks), `luckyos/store.py` (save queue → one commit per quiet minute), `luckyos/gitsync.py` (get up to date without touching your edits, commit only our files, push), `luckyos/tasks.py` (the `- [ ]` rule shared with the page), `luckyos/pipeline.py` (the CRM tables: read, and idempotent changes), `luckyos/jobs.py` (agent jobs: fixed kinds, tool allowlist, reports), `luckyos/fsutil.py` (atomic writes), `static/index.html` (the page).

The server is Python standard library only, bound to 127.0.0.1, with a strict Content-Security-Policy. The page loads two things from outside: the Archivo and Hanken Grotesk fonts (Google Fonts) and Mermaid 11.4.1 for diagrams (jsDelivr), both allowed by name in the CSP.
