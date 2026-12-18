
.PHONY: up down clean health seed test eval load validate

up:
	docker compose up --build -d

down:
	docker compose down

clean:
	docker compose down -v --remove-orphans

health:
	python tools/health.py

seed:
	python tools/seed.py

validate:
	python tools/validate_data.py

test:
	python -m pytest -q

eval:
	python tools/run_evaluation.py --config $(CONFIG) --repeats 2

load:
	python tools/run_load_test.py --config $(CONFIG) --concurrency $(CONCURRENCY) --requests 30
