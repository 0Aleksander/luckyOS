# luckyOS

A personal home screen for your Mac, on top of an Obsidian vault. Open **http://localhost:6767**: a cover flow of painted panels, one per part of life, with a dock, a clock and a `/` palette. One panel is a Harada-style lock-in checklist (Today, This week, One-offs, Season); every other panel shows a vault note, read live. `- [ ]` checklists in a note become tickable rows that write back to the note.

**No personal data lives in this repo.** Panels, pictures, words and the habit list are notes in your vault. The vault is the only database: ticks go into daily notes, then get committed and pushed after a quiet minute.

```
make test      # run the tests
make install   # (re)install the background service; starts at login
make restart   # restart after changing code
make logs      # see what it's doing
make stop      # turn it off
```

## Setup

Put your own paths in `local.mk` (ignored by git), for example:

```
VAULT       := /Users/you/Obsidian/my-vault
HOME_NOTE   := luckyOS/home.md      # table of panels: Panel | Line | Picture | Opens
HABITS_NOTE := luckyOS/habits.md    # JSON block of habits + a checklist of one-offs
ART_DIR     := luckyOS/art          # the paintings
HEALTH_NOTE := Health log.md
DAILY_DIR   := Daily                 # where the daily notes live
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
| `LUCKYOS_PORT` | `6767` | port, on 127.0.0.1 only |
| `LUCKYOS_DELAY` | `60` | seconds of quiet before commit + push |
| `LUCKYOS_STATE` | `~/Library/Application Support/luckyOS/queue.json` | the save queue |
| `LUCKYOS_NO_GIT` | unset | set to anything: write notes, never commit or push |

`make test` includes a privacy check: put words that must never be committed, one per line, in `local.denylist` (git-ignored).

MIT licence.

## Code

`server.py` (web + API, localhost only), `luckyos/logic.py` (routines, score, never miss twice), `luckyos/config.py` (habit note), `luckyos/vault.py` (daily-note blocks), `luckyos/store.py` (save queue → one commit per quiet minute), `luckyos/gitsync.py` (pull, commit only our files, push), `static/index.html` (the page). Standard library only.
