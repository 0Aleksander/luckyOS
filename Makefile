PLIST := com.luckyos.checkin.plist
AGENT := $(HOME)/Library/LaunchAgents/$(PLIST)

# Your own paths go in local.mk (not committed). Defaults:
VAULT       ?= $(HOME)/vault
HOME_NOTE   ?= luckyOS/home.md
HABITS_NOTE ?= luckyOS/habits.md
ART_DIR     ?= luckyOS/art
DAILY_DIR   ?= Daily
HEALTH_NOTE ?= Health log.md
AGENTS_NOTE ?= luckyOS/agents.md
JOBS_DIR    ?= Jobs
PYTHON      ?= $(shell command -v python3)
-include local.mk

test:
	$(PYTHON) -m unittest discover -s tests -t .

install:
	sed -e 's|@PYTHON@|$(PYTHON)|' -e 's|@REPO@|$(CURDIR)|' -e 's|@HOME@|$(HOME)|g' -e 's|@VAULT@|$(VAULT)|' \
	    -e 's|@HOME_NOTE@|$(HOME_NOTE)|' -e 's|@HABITS_NOTE@|$(HABITS_NOTE)|' -e 's|@ART_DIR@|$(ART_DIR)|' -e 's|@HEALTH_NOTE@|$(HEALTH_NOTE)|' -e 's|@DAILY_DIR@|$(DAILY_DIR)|' -e 's|@AGENTS_NOTE@|$(AGENTS_NOTE)|' -e 's|@JOBS_DIR@|$(JOBS_DIR)|' \
	    launchd/$(PLIST).in > $(AGENT)
	-launchctl bootout gui/$$(id -u) $(AGENT) 2>/dev/null
	launchctl bootstrap gui/$$(id -u) $(AGENT)
	@echo "luckyOS running: http://localhost:6767"

restart:
	launchctl kickstart -k gui/$$(id -u)/com.luckyos.checkin

stop:
	launchctl bootout gui/$$(id -u) $(AGENT)

logs:
	tail -n 50 -f $(HOME)/Library/Logs/luckyOS.log

.PHONY: test install restart stop logs
