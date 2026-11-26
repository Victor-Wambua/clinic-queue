.PHONY: install migrate seed run test lint format check simulate

install:
	uv sync

migrate:
	uv run python manage.py migrate

seed:
	uv run python manage.py seed_demo

run:
	uv run python manage.py runserver 127.0.0.1:8000

simulate:
	uv run python manage.py simulate --speed 60

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run djlint clinic/templates --check

format:
	uv run ruff check --fix .
	uv run ruff format .
	uv run djlint clinic/templates --reformat

check:
	uv run python manage.py check
	SECRET_KEY=ci-only-not-a-real-secret-key-0123456789-abcdefghijklmnop ALLOWED_HOSTS=example.test \
	  DJANGO_SETTINGS_MODULE=config.settings.prod uv run python manage.py check --deploy --fail-level WARNING
