"""Regenerate the synthetic fixtures in data/sample/. Fixed seed, nothing real.

Outputs:
* dataset.json  - clients and their contacts (what the lookup tools answer from)
* mailbox.json  - a few messages per connected client (what the inbox tool reads live)
* lookups.json  - company records the fixture third-party provider returns
"""

from __future__ import annotations

import json
import random
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from faker import Faker

SEED = 7
OUT = Path(__file__).resolve().parents[1] / "data" / "sample"

COMPANIES = ["Acme Studio", "Northwind Media", "Globex Creative", "Initech Labs",
             "Umbrella Brands", "Hooli Retail", "Vandelay Goods", "Stark Outdoor"]
STAGES = ["suggested", "reached_out", "replied", "meeting", "bounced"]
STAGE_WEIGHTS = [5, 4, 2, 1, 1]  # invented for the demo
WINDOW = (date(2026, 7, 1), date(2026, 11, 30))


def _slug(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def _domain(company: str) -> str:
    return _slug(company) + ".example.com"


def make_dataset(fake: Faker, rng: random.Random) -> dict:
    clients = [
        {"client_id": f"client-{i}", "name": f"Demo Agency {chr(64 + i)}", "crm": crm,
         "dashboard_token": f"dtok-{fake.lexify('????????????????')}"}
        for i, crm in ((1, "attio"), (2, "none"), (3, "attio"))
    ]
    contacts = []
    for client in clients:
        for _ in range(rng.randint(18, 30)):
            first, last, company = fake.first_name(), fake.last_name(), rng.choice(COMPANIES)
            suggested = fake.date_between_dates(WINDOW[0], WINDOW[1]).isoformat()
            contacts.append({
                "client_id": client["client_id"],
                "full_name": f"{first} {last}",
                "work_email": f"{_slug(first)}.{_slug(last)}@{_domain(company)}",
                "company": company,
                "title": fake.job(),
                "tier": rng.choice("ABC"),
                "suggested_on": suggested if rng.random() < 0.8 else None,
                "outcome_stage": rng.choices(STAGES, STAGE_WEIGHTS)[0],
            })
    return {"clients": clients, "contacts": contacts}


def make_mailbox(dataset: dict, rng: random.Random) -> dict:
    start = datetime(2026, 11, 2, 9, 0)
    boxes = {}
    for client in dataset["clients"]:
        if client["crm"] == "none":  # this client has not connected a mailbox
            continue
        me = f"founder@{_slug(client['name'])}.example.com"
        people = [c for c in dataset["contacts"] if c["client_id"] == client["client_id"]][:6]
        messages = []
        for i, person in enumerate(people):
            when = (start + timedelta(days=3 * i, hours=rng.randint(0, 8))).isoformat()
            first = person["full_name"].split()[0]
            messages.append({"date": when, "from": person["work_email"], "to": [me], "cc": [],
                             "subject": f"Re: catching up, {first}",
                             "snippet": f"Good to hear from you. {person['company']} is busy "
                                        "this quarter, let's talk in January.",
                             "labels": ["INBOX"], "headers": {}})
        messages.append({"date": start.isoformat(), "from": me,
                         "to": [people[0]["work_email"]], "cc": [],
                         "subject": "Draft: catching up", "snippet": "Not sent yet.",
                         "labels": ["DRAFT"], "headers": {}})
        crowd = [f"guest{n}@guests.example.com" for n in range(25)]
        messages.append({"date": (start + timedelta(days=1)).isoformat(),
                         "from": f"events@{_domain(people[1]['company'])}", "to": crowd,
                         "cc": [], "subject": f"Invite: {people[1]['company']} showcase",
                         "snippet": "Join us for the showcase evening.", "labels": ["INBOX"],
                         "headers": {"List-Unsubscribe": "<mailto:unsub@example.com>"}})
        boxes[client["client_id"]] = messages
    return boxes


INDUSTRIES = ["Design", "Media", "Software", "Consumer goods", "Retail", "Outdoor gear"]


def make_lookups(rng: random.Random) -> dict:
    return {_domain(c): {"name": c, "domain": _domain(c), "industry": rng.choice(INDUSTRIES),
                         "employees": 20 + 15 * i}
            for i, c in enumerate(COMPANIES)}


def main() -> None:
    fake = Faker()
    Faker.seed(SEED)
    rng = random.Random(SEED)
    OUT.mkdir(parents=True, exist_ok=True)
    dataset = make_dataset(fake, rng)
    files = {"dataset.json": dataset, "mailbox.json": make_mailbox(dataset, rng),
             "lookups.json": make_lookups(rng)}
    for name, data in files.items():
        (OUT / name).write_text(json.dumps(data, indent=2) + "\n")
    print(f"wrote {', '.join(files)} to {OUT}")


if __name__ == "__main__":
    main()
