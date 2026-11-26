# ClinicQueue: a queue that tells patients the truth

## The problem

Small clinics and dispensaries often run on a notebook. Reception writes names as people arrive. A nurse shouts one out when a room frees up. Three things go wrong, and they are all visible from the waiting bench:

- Patients do not know how long they will wait, so they either leave or hover at the door.
- Urgent cases get lost in the pile, or depend on whoever happens to notice.
- Calling by name on a shared screen or by voice tells a full room who is there for what.

Management cannot answer "how long do people wait?" either, because nothing is timed. I wanted to build the smallest system that fixes those three things without turning into a hospital records system.

## Goals and non-goals

Goals: a ticket for every patient; priority written down as rules, not memory; a public screen that shows numbers only; honest wait estimates; a record of every change; screens a receptionist learns in a minute on a tablet and that stay fast on a slow phone.

Non-goals: medical records, billing, NHIF/SHA integration, real SMS delivery and multi-site operation. The privacy story is simpler if the system holds only a name and an optional phone number.

## What I built

A Django 5 app with HTMX (vendored, no CDN) and SQLite. Three roles: reception checks patients in and books appointments; clinicians call, recall, skip, transfer and complete; admins see a daily dashboard and the audit trail. A public board shows "Now serving" per room and the next ticket numbers per line.

![Display board](screenshots/display-board.png)

All the queue rules live in two small places: `clinic/domain.py` (statuses, the table of legal moves, priority ordering; no database) and `clinic/services/tickets.py` (the only code allowed to change a ticket). Views stay thin.

## Design decisions and trade-offs

**1. The state machine is a table, and one module writes to it.** The alternative was a `status` field set from wherever a view needed it, perhaps with a state-machine library. I chose a plain dictionary of allowed moves and a single `_move()` function that locks the row, checks the table, applies the change and writes an audit event in one transaction. The test suite checks every one of the 64 status pairs against the table. The cost: a clinic cannot add a status without a developer. I accept that, because statuses change what the dashboard means.

**2. Order is computed when read, not stored.** I considered a stored priority score updated by a periodic job. It would have made the anti-starvation rule depend on a scheduler running. Instead the waiting list is sorted on each read by (effective level, time in line, id), where effective level is derived from priority and time waited. For queues of tens of people the sort is trivial, the rule is testable with plain datetimes, and there is nothing to run in the background. Every poll recomputes it, which would need caching at hundreds of waiting patients, not tens.

**3. Fairness against urgency.** The rule: a routine patient who has waited N minutes (45 by default) is treated as urgent. Emergencies are never overtaken, and nobody is bumped *into* emergency. Within a level it is first come, first served. The uncomfortable part is that a bumped routine patient who has waited 46 minutes goes ahead of an urgent patient who arrived two minutes ago. I made that choice on purpose and wrote it as a test: if aging only broke ties after priority, a stream of urgent cases could still starve a routine patient all morning.  N is a setting because the right value is a clinical decision, not mine. The audit event records when a call was changed by the rule, so the dashboard can say how often it mattered.

**4. Estimates from medians and rooms, not a queueing formula.** The textbook answer is an M/M/c model, which assumes arrival and service patterns clinics do not have. Instead the estimator takes the median of the last 20 completed consultations in that service line (within 7 days), blends towards the configured default when there are fewer than 5 samples, and then simulates the people ahead taking the earliest free room, with busy rooms assumed half finished. Medians, not means, because consultation lengths are skewed: one 55-minute case among eight 9-minute visits pulls the mean to about 14 minutes and leaves the median at 9. The next patient is far more likely to need 9 than 14. When no room is open the screen says so instead of inventing a number. Estimates are rounded to 5 minutes, because showing "37 minutes" implies precision the system does not have. The cost: this model has not been validated against a real clinic, only against simulated days.

**5. Polling, not websockets.** The board refreshes with an HTMX poll every 5 seconds. Server-sent events would be snappier, but they need long-lived connections and an async server, and clinic networks drop connections quietly. Polling recovers by itself and works through any proxy. The board shows a banner after a failed poll so staff do not trust a frozen screen.

**6. Double booking is prevented by the database.** The booking code checks capacity and assigns the lowest free place number. A partial unique index on (slot, date, place) is the actual guarantee, so a race between two receptionists cannot give the same place twice. SQLite is opened with `BEGIN IMMEDIATE` so concurrent writers queue instead of failing.

## How it is kept correct and safe

**Testing.** 254 tests, 95% line coverage on the last run, all offline. The pure rules (transitions, ordering, estimator) are tested with plain values. Services take an injected `now`, so the 44:59 versus 45:00 boundary and the grace period are exact and nothing sleeps. A full-flow test drives reception, clinician and admin through the real HTTP screens and then checks that every ticket's audit trail is a legal path through the state table.

**Failure modes I designed for.** A skipped patient who returns late is refused and recorded as a no-show rather than silently re-queued. A transfer closes the old ticket and issues a new one, keeping the original arrival time so waiting credit is not lost, and it is excluded from wait statistics so the same visit is not counted twice. An SMS gateway outage cannot block check-in: notifications run after the ticket is saved, and failures are logged, not raised.

**Privacy on a shared display.** The board never receives patient data. The template context contains rooms, ticket codes, counts and estimates. A test creates tickets with distinctive names and phone numbers and asserts none of them, nor any fragment, appears in the board HTML. The same discipline covers SMS text (ticket number only), the CSV export (no names or phones), and the notification log (phones masked). Clinician and reception screens do show names, because they have to. Ticket numbers on a public screen are still identifying to the person holding the slip, which is the point and also the limit: someone who sees you take a ticket can follow your number.

**Security.** Role checks on every staff view, CSRF on all writes, output escaping (a test submits a script tag as a name), a strict Content-Security-Policy with no inline scripts or styles, and production settings that refuse to start without a real `SECRET_KEY` and never enable `DEBUG`. `check --deploy` is clean on them.

## Things that went wrong on the way

- **The estimator flagged my own demo.** The first seed gave Maternal care a 97-minute median wait. The cause was not a bug: one room close to full use. Waits climb sharply as a room approaches full use, which is the main queueing lesson, so I rebalanced the synthetic mix.
- **A real bug caught by the flow test.** Phone numbers typed as "0700 000 001" were rejected, because the validator ran before the spaces were stripped. Reception types numbers with spaces. A form field that cleans before it validates fixed it.
- **A time-compressed demo needs a shared clock.** The board, reception and the simulator are separate processes, so a virtual clock stored in the database (development only, hard-off in production) was the simplest thing that let them agree.

## What I'd do differently, and what's next

- Run a sandbox SMS test with a real account; the adapter is written from documentation and untested live.
- Add a service worker so reception can keep issuing tickets during a short outage. Today the app is online-only; it degrades gracefully on dropped polls but does not work offline.
- Track patients who leave without being seen, which is the figure clinic managers most want.
- Validate the estimator against real consultation times. Until then it is a model, not a measurement.
- The dashboard medians only include patients who have started, so a bad morning looks better than it is until the queue clears. A "longest current wait" tile would show it.
- The audit table is append-only through the app; a database-level trigger would make that true against someone with database access.

## Status

Portfolio build. It runs locally with synthetic sample data: every name, number and figure in the screenshots is generated by `manage.py seed_demo`. It has no users and no deployment. Real SMS delivery is not verified. Medical records and insurance integration are deliberately out of scope.
