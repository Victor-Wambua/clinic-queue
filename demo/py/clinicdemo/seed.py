"""The synthetic starting state: a busy mid-morning at an invented dispensary.

Everything here is invented. The morning is replayed through the engine, not stored as a snapshot,
so the history the estimator reads (how long consultations took) comes from the same code that runs
when the visitor clicks. `ARRIVALS` is a fixed table, so the starting point is the same every time.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from .engine import EAT, Clinic

DAY = date(2026, 3, 2)  # a Monday; the real project's tests use the same date
OPEN_AT = datetime(2026, 3, 2, 8, 0, tzinfo=EAT)
START_NOW = datetime(2026, 3, 2, 10, 40, tzinfo=EAT)
CLOSE_AT = datetime(2026, 3, 2, 17, 0, tzinfo=EAT)

LINES = [("G", "General", 9, 0), ("M", "Maternal", 12, 1), ("P", "Paediatric", 9, 2)]
ROOMS = [("Room 1", "G"), ("Room 2", "G"), ("Room 3", "M"), ("Room 4", "P")]
SLOT_CAPACITY = {"G": 2, "M": 1, "P": 1}

# Consultation lengths in minutes, used in turn by each service line during the replayed morning.
DURATIONS = {
    "G": [10, 14, 9, 16, 11, 12, 15, 10, 13, 9, 14, 11],
    "M": [14, 11, 19, 16],
    "P": [8, 12, 9, 14, 18],
}
ROOM_2_OPENS_AFTER = 100  # minutes after 08:00
# These patients were called and did not come to the room.
NO_SHOWS = {"G-004", "P-002"}

PRIORITY = {"r": "routine", "u": "urgent", "e": "emergency"}

# (minutes after 08:00, line, priority, return visit, name, phone). All invented.
ARRIVALS = [
    (5, "G", "r", 1, "Nancy Njoroge", "0700 000 100"),
    (12, "G", "r", 0, "Nancy Kariuki", ""),
    (17, "G", "r", 0, "Halima Chege", ""),
    (20, "P", "r", 0, "Amina Mutua", "0700 000 103"),
    (22, "G", "r", 0, "Grace Wafula", ""),
    (29, "G", "r", 0, "Isaac Mutua", ""),
    (34, "G", "r", 0, "Dennis Mutua", "0700 000 106"),
    (35, "M", "r", 0, "Nancy Tanui", ""),
    (41, "G", "u", 0, "Halima Simiyu", ""),
    (46, "G", "r", 0, "Eunice Langat", "0700 000 109"),
    (48, "P", "r", 0, "Zawadi Gitau", ""),
    (51, "G", "r", 0, "Njeri Ekai", ""),
    (56, "G", "u", 0, "Samuel Kiprono", "0700 000 112"),
    (62, "G", "r", 0, "Mwende Odhiambo", ""),
    (70, "M", "r", 1, "Faith Barasa", "0700 000 115"),
    (71, "G", "r", 0, "Pauline Imbuga", ""),
    (75, "G", "u", 0, "Teresia Maina", ""),
    (81, "P", "r", 0, "Halima Hussein", ""),
    (84, "G", "u", 0, "Omar Maina", ""),
    (89, "G", "r", 0, "Daniel Ochieng", "0700 000 121"),
    (95, "G", "r", 0, "Amina Kariuki", ""),
    (97, "P", "u", 0, "Nancy Opiyo", "0700 000 124"),
    (100, "G", "r", 0, "Yusuf Imbuga", ""),
    (109, "G", "r", 0, "Purity Karanja", "0700 000 127"),
    (114, "G", "u", 0, "Brian Kariuki", ""),
    (118, "G", "r", 0, "Rose Ekai", "0700 000 130"),
    (118, "P", "r", 0, "Janet Mwangi", ""),
    (121, "G", "u", 0, "Achieng Njoroge", ""),
    (125, "G", "r", 0, "Joseph Ekai", ""),
    (128, "G", "r", 0, "Teresia Imbuga", "0700 000 136"),
    (131, "M", "r", 0, "Nancy Chege", "0700 000 160"),
    (135, "G", "u", 0, "Omar Simiyu", ""),
    (139, "G", "r", 0, "George Kariuki", ""),
    (139, "P", "r", 0, "Eunice Ekai", ""),
    (141, "G", "u", 1, "Hassan Kiprono", "0700 000 161"),
    (144, "G", "r", 0, "Wekesa Imbuga", "0700 000 142"),
    (146, "G", "r", 0, "Teresia Chege", ""),
    (146, "M", "r", 0, "Linet Wambui", "0700 000 162"),
    (147, "M", "u", 0, "Mwende Naliaka", ""),
    (148, "P", "r", 0, "Achieng Barasa", "0700 000 163"),
    (151, "P", "r", 0, "Isaac Opiyo", ""),
    (152, "G", "r", 0, "Wanjiru Gitau", ""),
    (153, "P", "r", 0, "Salma Abdi", ""),
    (155, "G", "r", 0, "Halima Mutua", ""),
]

BOOKINGS = [  # (line, "HH:MM", name, phone)
    ("G", "10:00", "Kevin Wekesa", "0700 000 201"),
    ("G", "10:30", "Rehema Gitau", "0700 000 202"),
    ("G", "11:00", "Brian Odhiambo", ""),
    ("G", "11:00", "Zawadi Opiyo", "0700 000 203"),
    ("G", "11:30", "Moses Karanja", ""),
    ("M", "11:00", "Faith Cheruiyot", "0700 000 204"),
    ("P", "11:30", "Isaac Maina", ""),
]

WALKIN_NAMES = [  # used by the "add 5 walk-ins" button
    "Linet Ekai", "Samuel Langat", "Zainab Simiyu", "Kamau Tanui", "Mwende Barasa",
    "Dennis Rotich", "Naliaka Abdi", "Otieno Juma", "Salma Wafula", "Baraka Kiprono",
    "Eunice Imbuga", "Yusuf Mutua", "Janet Hussein", "Teresia Njoroge", "George Chege",
]  # fmt: skip


def new_clinic() -> Clinic:
    clinic = Clinic()
    for prefix, name, minutes, order in LINES:
        clinic.add_line(prefix, name, minutes, order)
    for name, prefix in ROOMS:
        clinic.add_room(name, prefix)
    for prefix in clinic.lines:
        minute = 8 * 60 + 30
        while minute <= 15 * 60 + 30:
            clinic.add_slot(
                prefix, DAY.weekday(), time(minute // 60, minute % 60), 30, SLOT_CAPACITY[prefix]
            )
            minute += 30
    return clinic


def seeded_clinic() -> Clinic:
    clinic = new_clinic()
    for line, hhmm, name, phone in BOOKINGS:
        slot = next(
            s for s, _free in clinic.availability(line, DAY) if f"{s.start_time:%H:%M}" == hhmm
        )
        clinic.book(slot.pk, DAY, patient_name=name, phone=phone, now=OPEN_AT)

    arrivals = list(ARRIVALS)
    durations = {k: iter(v * 4) for k, v in DURATIONS.items()}
    end_at: dict[int, datetime] = {}
    start_at: dict[int, datetime] = {}
    clinic.rooms["Room 2"].is_open = False  # the second General clinician started late
    t = OPEN_AT
    while t <= START_NOW:
        if t == OPEN_AT + timedelta(minutes=ROOM_2_OPENS_AFTER):
            clinic.rooms["Room 2"].is_open = True
        for _minutes, line, prio, is_return, name, phone in [
            a for a in arrivals if OPEN_AT + timedelta(minutes=a[0]) == t
        ]:
            clinic.check_in(
                line=line,
                patient_name=name,
                phone=phone,
                priority=PRIORITY[prio],
                is_return=bool(is_return),
                now=t,
            )
        for room in sorted(clinic.rooms):
            cur = clinic.active_in_room(room)
            if cur and cur.status == "in_service" and t >= end_at[cur.pk]:
                clinic.complete(cur.pk, now=t)
                cur = None
            elif cur and cur.status == "called" and t >= start_at[cur.pk]:
                if cur.code() in NO_SHOWS:
                    clinic.skip(cur.pk, now=t)
                    cur = None
                else:
                    clinic.start(cur.pk, now=t)
                    end_at[cur.pk] = t + timedelta(minutes=next(durations[cur.line]))
            if cur is None and clinic.rooms[room].is_open:
                called = clinic.call_next(room, now=t)
                if called:
                    start_at[called.pk] = t + timedelta(minutes=1)
        t += timedelta(minutes=1)
    return clinic
