# ClinicQueue

**Live demo: <https://victor-wambua.github.io/clinic-queue/>** (static, runs in your browser on invented data)

**Queue and appointment management for small clinics and dispensaries.** Patients get a ticket, a public screen shows ticket numbers (never names), and clinicians call the next patient with urgent cases and long waiters handled by written rules.

[![CI](https://github.com/Victor-Wambua/clinic-queue/actions/workflows/ci.yml/badge.svg)](https://github.com/Victor-Wambua/clinic-queue/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB)
![Django 5](https://img.shields.io/badge/django-5.x-0C4B33)
![HTMX](https://img.shields.io/badge/htmx-2.0-3D72D7)

> **Status:** portfolio build. Runs locally with synthetic sample data. Not deployed anywhere, not used by any clinic. The SMS adapter for Africa's Talking has never been run against the live API.

![The waiting-room display board, dark, with one room calling a patient](docs/screenshots/display-board.png)

## Live demo

<https://victor-wambua.github.io/clinic-queue/> shows reception, the clinician console and the public display board side by side, with a simulated clock you advance by hand. It is static: no server and no database.

- **Approach.** The repository's own `clinic/domain.py` (legal moves, priority order, anti-starvation) and `clinic/services/estimator.py` (rolling median, rooms model) are copied unmodified at build time and run by Python (Pyodide, served from the same site). A small in-memory engine in `demo/py/clinicdemo/` replaces the Django ORM services.
- **Kept honest.** `demo/tests/scenarios.json` holds 7 scenarios whose results were recorded from the real Django services. `tests/test_demo_parity.py` replays them on Django; `demo/tests/test_engine_parity.py` replays them on the demo engine. Both run in CI.
- **Simulated.** Clock, text messages (shown, not sent), people and history. No login, roles, dashboard or HTMX polling.
- **Offline and private.** After one visit it works offline; state stays in your browser; no third-party requests.
- Build and test locally: `cd demo && npm ci && npm run build && npm run serve`, then `npm test` (Playwright needs `npx playwright install chromium`).

![The demo: reception, clinician console and display board side by side](docs/screenshots/demo-all-three.png)

## The problem

In many small clinics the queue is a notebook at reception. Patients sit for hours not knowing when they will be seen. Urgent cases get missed in the pile, and routine patients can be passed over all morning. Nobody can say how long the wait really is, so nobody can plan staffing. Public screens that call patients by name expose who is sick, and who is pregnant, to the whole room.

## What it does

- **Check-in** for walk-ins and booked patients. Each patient gets a ticket such as `G-014` (General), `M-007` (Maternal) or `P-021` (Paediatric). Service lines are configurable in the admin site.
- **Priority**: routine, urgent or emergency, plus a "return visit" flag. Reception can change priority while a patient waits.
- **Clinician console**: call next, recall, start, complete, skip (no-show) and transfer to another service. Calling is priority-aware, with an **anti-starvation rule**: a routine patient who has waited more than N minutes (default 45) is treated as urgent.
- **Skip with grace period**: a skipped patient can rejoin within N minutes (default 10), then becomes a recorded no-show.
- **Public display board**: full screen, dark, large type. Shows "Now serving" per room and the next ticket numbers per line, with an estimated wait. Updates by HTMX polling every 5 seconds, announces changes politely to screen readers, and shows a banner if the connection drops. **Names never appear.**
- **Wait estimates** from a rolling median of recent consultation times, with fallbacks when there is little data (see [the case study](docs/CASE-STUDY.md)).
- **Appointments**: weekly slot templates per service line, booking by reception, a capacity limit enforced in the database, late-arrival handling (a booked patient who is late joins like a walk-in), and automatic no-show marking.
- **SMS-style notifications** through a pluggable `Notifier`: "ticket G-014, you are 3rd in line", "please proceed to Room 2". Messages carry the ticket number, not the name. Console, file and in-memory notifiers ship, plus an Africa's Talking-shaped adapter that is **unverified against the live API** and never called by the tests.
- **Admin dashboard**: patients seen, median wait, median consultation time, no-show rate, busiest hours (inline SVG, no chart library), per-service table, CSV export without names or phone numbers, and a per-ticket **audit trail** (who, what, when). The app never edits or deletes audit rows (the model refuses).
- **Roles** as Django groups: `reception`, `clinician`, `admin`. Staff screens need a login. Reception cannot call patients; clinicians cannot register them.
- `manage.py seed_demo` builds a synthetic clinic and a simulated busy morning. `manage.py simulate` runs a time-compressed stream of arrivals so you can watch the board move.

| Reception (check-in and live queue) | Clinician console (dark mode) |
| --- | --- |
| ![Reception](docs/screenshots/reception.png) | ![Clinician console](docs/screenshots/clinician-dark.png) |

| Admin dashboard (previous simulated day) | Appointments |
| --- | --- |
| ![Dashboard](docs/screenshots/dashboard.png) | ![Appointments](docs/screenshots/appointments.png) |

Reception on a phone (the layout works from 360px up):

<img src="docs/screenshots/reception-mobile.png" alt="Reception check-in form on a phone" width="260">

## Quick start

Needs [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you).

```bash
git clone https://github.com/Victor-Wambua/clinic-queue.git
cd clinic-queue
uv sync
uv run python manage.py migrate
uv run python manage.py seed_demo
uv run python manage.py runserver
```

Then open:

- <http://127.0.0.1:8000/board/> the public display board (no login)
- <http://127.0.0.1:8000/login/> staff sign-in. After `seed_demo` the demo accounts are `reception`, `clinician` and `admin`, each with the password `clinic-demo`. These exist only in the synthetic seed data.

`seed_demo` pins the app clock to 10:40 so the demo always opens on a busy morning, and the clock then runs in real time. It also generates six earlier days so the dashboard and estimator have history. To watch live arrivals, in a second terminal:

```bash
uv run python manage.py simulate --speed 60     # 1 real second = 1 simulated minute
```

Add `--real-clock` to `seed_demo` to use the machine's real time instead. The Makefile has shortcuts: `make test`, `make lint`, `make seed`, `make run`.

## How it works

```mermaid
flowchart LR
  R[Reception<br/>check-in, bookings] -->|HTMX / forms| V[Django views]
  C[Clinician console<br/>call, skip, transfer] -->|HTMX / forms| V
  B[Display board<br/>public, ticket numbers only] -->|poll every 5 s| V
  A[Admin dashboard<br/>stats, CSV, audit] --> V
  V --> S[services<br/>tickets, appointments, estimator, stats]
  S --> D[(domain rules<br/>state table, ordering)]
  S --> DB[(SQLite)]
  S --> N[Notifier<br/>console, file, Africa's Talking-shaped]
```

Ticket life cycle (the legal moves live in one table, `clinic/domain.py`):

```mermaid
stateDiagram-v2
  [*] --> waiting: check-in
  waiting --> called: call next
  called --> in_service: start
  called --> skipped: skip
  skipped --> waiting: rejoin within grace
  skipped --> no_show: grace expires
  in_service --> completed: complete
  waiting --> cancelled
  waiting --> transferred
  called --> transferred
  in_service --> transferred
```

Key decisions (details in [docs/CASE-STUDY.md](docs/CASE-STUDY.md)):

- **One door for changes.** Every ticket change goes through `clinic/services/tickets.py`, which checks the state table, runs in a transaction and writes an audit event. Views never set `status` directly.
- **Order is computed when read**, not stored. The anti-starvation bump needs no background job.
- **Estimates are a medians-and-rooms model**, not a queueing-theory formula, so they behave sensibly with little data.
- **Server-rendered, HTMX vendored** (`clinic/static/clinic/htmx.min.js`, v2.0.4). Forms work without JavaScript. No CDN, no inline scripts or styles, so a strict Content-Security-Policy is on.
- **Booking safety is in the database**: a partial unique index stops the same slot place being taken twice, even if the capacity check races.

## Configuration

Development needs none of this. Production needs `SECRET_KEY` and `ALLOWED_HOSTS`. See `.env.example`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DJANGO_SETTINGS_MODULE` | `config.settings.dev` (`manage.py`), `config.settings.prod` (wsgi/asgi) | Settings module |
| `SECRET_KEY` | none (prod refuses to start without 50+ characters) | Django secret |
| `ALLOWED_HOSTS` | none (required in prod) | Comma-separated hostnames |
| `DATABASE_PATH` | `db.sqlite3` | SQLite file |
| `CLINIC_NAME` | `Demo Dispensary` | Shown on screens and in SMS text |
| `QUEUE_STARVATION_MINUTES` | `45` | Routine patients waiting longer are treated as urgent |
| `QUEUE_SKIP_GRACE_MINUTES` | `10` | Time a skipped patient may rejoin |
| `QUEUE_NOTIFY_POSITION` | `3` | Position at which an SMS is sent |
| `APPOINTMENT_LATE_GRACE_MINUTES` | `15` | A booked patient later than this joins as a walk-in |
| `APPOINTMENT_NO_SHOW_MINUTES` | `60` | Unarrived bookings become no-shows after this |
| `ESTIMATOR_WINDOW_SIZE` / `_DAYS` / `_MIN_SAMPLES` | `20` / `7` / `5` | Rolling-median window and fallback threshold |
| `NOTIFIER` | `console` | `console`, `file` or `africastalking` (unverified) |
| `NOTIFIER_FILE` | `outbox/sms.jsonl` | Where the file notifier writes |
| `AT_USERNAME`, `AT_API_KEY`, `AT_SENDER_ID` | empty | Africa's Talking adapter credentials |

Production settings turn on HTTPS redirect, HSTS and secure cookies (set `BEHIND_TLS_PROXY=0` only for plain-HTTP testing), never enable `DEBUG`, and disable the simulation clock. Run `uv run python manage.py collectstatic` and serve with any WSGI server (`uv sync --extra prod` adds gunicorn).

## Testing

```bash
uv run pytest                              # 254 tests, no network, a few seconds
uv run pytest --cov=clinic                 # 95% line coverage on the last run
make lint                                  # ruff + djlint
make check                                 # manage.py check, plus check --deploy on the prod settings
```

Last run: **254 passed**, 95% coverage. What is covered:

- **State machine**: every status pair is tested against the transition table. Invalid moves are rejected and leave no audit row.
- **Ordering**: priority levels, first-come-first-served within a level, the anti-starvation threshold (including 44 min 59 s versus 45 min), a configurable threshold, and emergencies never being overtaken.
- **Skip, grace, rejoin, transfer**, including exact grace-period boundaries.
- **Estimator**: median versus a long outlier, default and blended fallbacks, rooms model, display rounding.
- **Appointments**: capacity, cancellation freeing a place, the database constraint, on-time, early and late arrival.
- **Permissions**: anonymous redirect, 403s for the wrong role, POST-only endpoints, CSRF.
- **Privacy**: the board HTML, SMS text, CSV export and notification log contain no names or full phone numbers; security headers; no inline scripts or styles.
- **Full flow**: reception, clinician and admin through the real HTTP screens, with the audit chain checked for every ticket.
- **Simulation**: seeded days produce legal audit chains; the compressed simulation runs and restores the clock.

CI (`.github/workflows/ci.yml`) runs ruff, djlint, `manage.py check`, `check --deploy` on the production settings, a migrations check and the tests on every push and pull request.

## Project layout

```
config/settings/     base, dev, prod (env-driven, no DEBUG), test
clinic/domain.py     statuses, legal transitions, priority ordering (pure, no database)
clinic/models.py     ServiceLine, Room, Ticket, TicketEvent (audit), AppointmentSlot, Appointment
clinic/services/     tickets, appointments, estimator, notifications, stats
clinic/views/        reception, clinician, board, dashboard
clinic/templates/    server-rendered pages and HTMX partials
clinic/static/       app.css, board.css, vendored htmx
clinic/demo/         discrete-event day simulator used by seed_demo and simulate
tests/               pytest + pytest-django (test_demo_parity.py replays the demo scenarios)
demo/                static browser demo: page, in-memory engine, Playwright tests
docs/                CASE-STUDY.md and screenshots
```

## Status and roadmap

Works today: everything listed above, with synthetic data. Known limits:

- **No medical records and no insurance integration** (NHIF/SHA). Names and phone numbers are the only patient data, by design.
- **Real SMS is unproven.** The Africa's Talking adapter has only had its request shape unit-tested.
- **One clinic, one SQLite file.** No multi-site support, no replication.
- **Online only.** The board and consoles need the server. They tolerate dropped polls, but there is no offline mode or service worker.
- **Estimates are not validated against a real clinic.** They are a sensible model, checked on simulated days only.
- Dashboard waits count patients who have started; people still waiting are not in the median until they are seen.

Next steps:

1. Run a sandbox SMS test with a real account and fix whatever the live API disagrees with.
2. A service worker so reception can keep issuing tickets during short outages and sync afterwards.
3. Walk-away tracking ("left without being seen") and a staffing suggestion from the busiest-hours data.
4. Per-clinician rooms (one person, one room) and breaks.
5. Swahili and English text on the board and SMS.

## Author

Built by Victor Wambua — [portfolio](https://victor-wambua.github.io/victor-portfolio/) · [case studies](https://github.com/Victor-Wambua/case-studies)

Licensed under the [MIT License](LICENSE).
