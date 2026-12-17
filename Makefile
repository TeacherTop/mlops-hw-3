.PHONY: up health test down clean

up: .env
	docker compose up -d --build --wait

health:
	docker compose exec -T agent python health.py

test:
	docker compose exec -T nimbus python nimbus.py
	docker compose exec -T agent python -m pytest -q

down:
	docker compose down

clean:
	docker compose down -v

.PHONY: seed
seed:
	docker compose exec -T nimbus python nimbus.py
	docker compose exec -T agent python rag.py

.PHONY: check-rag
check-rag:
	docker compose exec -T agent python check_rag.py

.env:
	@umask 077; for user in ALICE ANTON OLGA BORIS; do echo "$${user}_TOKEN=$$(openssl rand -hex 32)"; done > .env

.PHONY: rebuild-memory
rebuild-memory:
	docker compose exec -T agent python -c "import memory; memory.rebuild()"

.PHONY: metrics traces
metrics:
	docker compose exec -T agent python metrics.py $(IDS)

traces:
	docker compose exec -T agent python trace_demo.py
	docker compose exec -T agent python trace_retry.py

CONFIG ?= baseline
SETS ?= eval extra
REPEATS ?= 2
.PHONY: eval
eval:
	docker compose exec -T -e PROFILE="$(CONFIG)" -e SETS="$(SETS)" -e CASES="$(CASES)" -e REPEATS="$(REPEATS)" agent python evaluate.py
