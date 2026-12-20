"""Independent business simulation. No imports from the reporting pipeline."""

import json
from datetime import date, timedelta, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from faker import Faker
from pydantic import BaseModel, PositiveInt, Field
from typing import Annotated, Any

Rate = Annotated[float, Field(ge=0, le=1)]


class Config(BaseModel):
    leads: PositiveInt = 1000
    accounts: PositiveInt = 5
    sources: PositiveInt = 2
    start: date = date(2026, 12, 1)
    end: date = date(2026, 12, 31)
    duplicates: Rate = 0.15
    bookings: Rate = 0.6
    paid: Rate = 0.6
    canceled: Rate = 0.2
    extras: Rate = 0.4
    unmatched: Rate = 0.02
    disorder: Rate = 1.0
    seed: int = 42


def generate(folder: Path, c: Config) -> list[dict[str, Any]]:
    if c.start > c.end or c.paid + c.canceled > 1:
        raise ValueError("Неверный период или сумма долей paid и canceled выше 1")
    folder.mkdir(parents=True, exist_ok=True)
    fake = Faker("ru_RU")
    fake.seed_instance(c.seed)
    rng = fake.random
    days = (c.end - c.start).days + 1
    baseline = [
        dict(leads=0, bookings=0, prepayments=0, nights=0, cancellations=0, converted=0)
        for _ in range(days)
    ]
    events: list[tuple[datetime, bytes]] = []
    for i in range(c.leads):
        day = rng.randrange(days)
        totals = baseline[day]
        totals["leads"] += 1
        dt = datetime.combine(
            c.start + timedelta(days=day),
            datetime.min.time(),
            timezone(timedelta(hours=3)),
        ) + timedelta(seconds=rng.randrange(85000))
        key = fake.uuid4()
        source = f"channel-{i % c.sources}"
        account = str(i // c.sources % c.accounts + 1)

        def emit(
            kind: str, prefix: str, minute: int, parent: str | None = None, **extra: int
        ) -> None:
            ts = dt + timedelta(minutes=minute)
            event = dict(
                v=1,
                kind=kind,
                external_id=prefix + key,
                source=source,
                account=account,
                occurred_at=ts.isoformat(),
                parent=parent,
                **extra,
            )
            events.append(
                (ts, json.dumps(event, separators=(",", ":")).encode() + b"\n")
            )

        if rng.random() >= c.unmatched:
            emit("visit", "V", 0)
        emit("lead", "F", 1, "V" + key)
        if rng.random() >= c.bookings:
            continue
        totals["bookings"] += 1
        nights = rng.randint(1, 7)
        emit("booking", "B", 2, "F" + key, nights=nights)
        status = rng.random()
        if status < c.paid:
            totals["converted"] += 1
            totals["prepayments"] += 1
            totals["nights"] += nights
            emit("payment", "P", 3, "B" + key)
            if rng.random() < c.extras:
                emit("payment", "X", 4, "B" + key)
        elif status < c.paid + c.canceled:
            totals["cancellations"] += 1
            emit("cancel", "C", 3, "B" + key)
    expected = []
    for i, row in enumerate(baseline):
        rate = Decimal(100 * row["converted"]) / max(row["leads"], 1)
        expected.append(
            dict(
                day=str(c.start + timedelta(days=i)),
                **row,
                conversion=float(
                    rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                ),
            )
        )
    (folder / "expected.json").write_text(json.dumps(expected, indent=2))
    events.sort(key=lambda pair: pair[0])
    rows = [line for _, line in events]
    with (folder / "original.jsonl").open("wb") as file:
        file.writelines(rows)
    indices = [i for i in range(len(rows)) if rng.random() < c.disorder]
    moved = [rows[i] for i in indices]
    rng.shuffle(moved)
    for i, line in zip(indices, moved):
        rows[i] = line
    with (folder / "shuffled.jsonl").open("wb") as file:
        file.writelines(rows)
    with (folder / "duplicates.jsonl").open("wb") as file:
        for line in rows:
            file.write(line)
            if rng.random() < c.duplicates:
                file.write(line)
    return expected
