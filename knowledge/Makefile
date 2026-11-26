COMPOSE = docker compose -p cluster-kb-demo -f compose.yml
NODE = a01n01
AT = 2026-10-01T09:01:00Z
MIGRATIONS = ../seminar02/migrations
PSQL = $(COMPOSE) exec -T postgres psql -U kb -d cluster_kb_demo -v ON_ERROR_STOP=1
PYTHON ?= python3
V2_RESULTS ?= demo-v2
DEMO_INPUT = all --node $(NODE) --at $(AT) --demo-profile
V2_INPUT = --v2 "$(V2_RESULTS)"

.PHONY: prepare demo demo-text report force-report test test-db
.DELETE_ON_ERROR:

prepare:
	$(COMPOSE) up -d --wait postgres
	PSQL="$(PSQL) -q" bash ../scripts/migrate.sh $(MIGRATIONS)
	$(COMPOSE) build app

ifeq ($(strip $(DATABASE_URL)),)
KB = $(COMPOSE) run --rm --no-deps -T app python -m kb
demo demo-text report.html: prepare

test-db: prepare
	$(COMPOSE) run --rm --no-deps -e KB_TEST_MUTATE_DEMO=1 app python -m unittest discover -s kb -p 'test_*.py' -v
else
KB = $(PYTHON) -m kb
test-db: test
endif

demo:
	$(KB) $(DEMO_INPUT)
	$(KB) all $(V2_INPUT)

demo-text:
	$(KB) $(DEMO_INPUT) $(V2_INPUT) --format text

report: report.html

report.html: force-report
	$(KB) $(DEMO_INPUT) $(V2_INPUT) --format html > $@

force-report:

test:
	$(PYTHON) -m unittest discover -s kb -p 'test_*.py' -v

.PHONY: demo-local test-db-local

demo-local:
	PYTHON="$(PYTHON)" bash local-demo.sh
	$(PYTHON) -m kb all --v2 "$(V2_RESULTS)"

test-db-local:
	PYTHON="$(PYTHON)" bash local-demo.sh test
