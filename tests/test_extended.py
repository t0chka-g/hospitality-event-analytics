"""Contract tests, including adversarial delivery sequences against real PostgreSQL."""

import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import db
from app.analytics import (
    breakdown,
    csv_report,
    default_period,
    funnel,
    reconcile,
    report,
    totals,
)
from app.domain import Event
from app.importer import InjectedFailure, import_file

DAY = date(2026, 12, 20)
NEXT = date(2026, 12, 21)


def event(kind, key, time, parent=None, **extra):
    row = dict(
        v=1,
        source="vk",
        account="1",
        kind=kind,
        external_id=key,
        occurred_at=f"2026-12-20T{time}:00Z",
    )
    if parent is not None:
        row["parent"] = parent
    return row | extra


VISIT = event("visit", "V", "19:00")
LEAD = event("lead", "42", "19:01", "V")
BOOK = event("booking", "B", "20:00", "42", nights=3)
FIRST = event("payment", "P1", "20:59", "B")
LATER = event("payment", "P2", "21:00", "B")
CANCEL = event("cancel", "C", "20:30", "B")
CHAIN = [VISIT, LEAD, BOOK, FIRST, LATER]


def write(folder, rows):
    path = Path(folder) / "events.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def scalar(query):
    with db.engine.connect() as conn:
        return conn.scalar(text(query))


@pytest.mark.parametrize(
    "bad",
    [
        {},
        LEAD | {"v": 2},
        LEAD | {"v": True},
        LEAD | {"v": 1.0},
        LEAD | {"kind": "unknown"},
        LEAD | {"external_id": ""},
        LEAD | {"occurred_at": "2026-12-20T19:01:00"},
        LEAD | {"extra": True},
        VISIT | {"parent": "x"},
        LEAD | {"nights": 5},
        BOOK | {"nights": 0},
        BOOK | {"nights": True},
        BOOK | {"nights": 2.5},
        FIRST | {"parent": None},
    ],
)
def test_reject_invalid_contract(bad):
    with pytest.raises(ValidationError):
        Event.model_validate_json(json.dumps(bad).encode())


def test_equivalent_offsets(tmp_path):
    other = FIRST | {"occurred_at": "2026-12-20T23:59:00+03:00"}
    parsed = Event.model_validate_json(json.dumps(other))
    assert parsed.occurred_at == datetime(2026, 12, 20, 20, 59, tzinfo=UTC)
    result = import_file(write(tmp_path, [FIRST, other]))
    assert (result["accepted"], result["duplicate"], result["conflict"]) == (1, 1, 0)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE events SET nights=0 WHERE kind='booking'",
        "UPDATE events SET parent=NULL WHERE kind='payment'",
        "UPDATE events SET account='unknown'",
        "UPDATE events SET external_id='P1' WHERE external_id='P2'",
        "UPDATE deliveries SET event_id=-1",
    ],
)
def test_database_constraints(tmp_path, sql):
    import_file(write(tmp_path, CHAIN))
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        conn.execute(text(sql))


def test_empty(tmp_path):
    result = import_file(write(tmp_path, []))
    assert result["position"] == result["accepted"] == 0
    assert [r["day"] for r in report(DAY, NEXT)] == [DAY, NEXT]
    assert all(r["conversion"] == r["nights"] == 0 for r in report(DAY, NEXT))
    assert default_period() == (date(2026, 12, 1), date(2026, 12, 31))


def test_invalid_lines_and_conflicts_are_audited(tmp_path):
    # A bad line must not hide a later event or change the canonical version.
    path = write(tmp_path, [LEAD, BOOK, BOOK | {"nights": 9}, BOOK, {}])
    with path.open("ab") as out:
        out.write(b"{bad json}\n" + json.dumps(FIRST).encode())
    result = import_file(path)
    assert [
        result[k] for k in ("accepted", "conflict", "duplicate", "invalid", "position")
    ] == [3, 1, 1, 2, 7]
    assert report(DAY, DAY)[0]["nights"] == 3
    assert (
        scalar(
            "SELECT count(*) FROM deliveries WHERE outcome='invalid' AND error IS NOT NULL"
        )
        == 2
    )
    assert (
        json.loads(scalar("SELECT payload FROM deliveries WHERE outcome='conflict'"))[
            "nights"
        ]
        == 9
    )
    counts = reconcile()
    assert [
        counts[k]
        for k in ("received", "unique", "duplicate", "invalid", "conflict", "pending")
    ] == [7, 3, 1, 2, 1, 1]


def test_dependencies_across_files_and_late_correction(tmp_path):
    for row in (LATER, BOOK, LEAD):
        import_file(write(tmp_path, [row]))
        assert reconcile()["pending"] == 1
    assert [r["nights"] for r in report(DAY, NEXT)] == [0, 3]
    import_file(write(tmp_path, [FIRST, VISIT]))
    assert reconcile()["pending"] == 0
    before, after = report(DAY, NEXT)
    assert (before["nights"], after["nights"]) == (3, 0)
    assert before["conversion"] == 100
    import_file(write(tmp_path, [CANCEL]))
    changed = report(DAY, DAY)[0]
    assert changed["cancellations"] == 1
    assert changed["conversion"] == changed["nights"] == changed["prepayments"] == 0


@pytest.mark.parametrize(
    ("cancel_time", "sold"), [("20:58", 0), ("20:59", 0), ("21:01", 1)]
)
def test_cancel_arrives_first(tmp_path, cancel_time, sold):
    import_file(
        write(tmp_path, [event("cancel", "X", cancel_time, "B"), *reversed(CHAIN)])
    )
    day = report(DAY, DAY)[0]
    assert day["prepayments"] == sold
    assert day["nights"] == 3 * sold
    assert sum(row["cancellations"] for row in report(DAY, NEXT)) == 1 - sold


def test_several_bookings_one_conversion(tmp_path):
    rows = [
        *CHAIN,
        BOOK | {"external_id": "B2", "nights": 5},
        LATER | {"external_id": "P3", "parent": "B2"},
    ]
    import_file(write(tmp_path, rows))
    first, second = report(DAY, NEXT)
    assert (first["bookings"], first["converted"], first["conversion"]) == (2, 1, 100)
    assert (
        second["leads"],
        second["conversion"],
        second["nights"],
        second["prepayments"],
    ) == (0, 0, 5, 1)


def test_backfill_has_own_checkpoint(tmp_path):
    path = write(tmp_path, [VISIT, LEAD, BOOK, LATER])
    result = import_file(path, start=NEXT, end=NEXT)
    assert (result["accepted"], result["skipped"]) == (1, 3)
    assert reconcile()["pending"] == 1
    imported = import_file(path, start=DAY, end=DAY, resume=True)
    assert (imported["accepted"], imported["skipped"]) == (3, 1)
    assert report(NEXT, NEXT)[0]["nights"] == 3


def test_dry_run_rolls_back_all_batches(tmp_path):
    path = write(tmp_path, [*CHAIN, BOOK, BOOK | {"nights": 9}, {}])
    result = import_file(path, batch_size=2, dry_run=True)
    assert [result[k] for k in ("accepted", "duplicate", "invalid", "conflict")] == [
        5,
        1,
        1,
        1,
    ]
    for table in ("sources", "accounts", "events", "deliveries", "checkpoints", "runs"):
        assert scalar(f"SELECT count(*) FROM {table}") == 0


def test_modified_file_never_skips_changed_prefix(tmp_path):
    with pytest.raises(InjectedFailure):
        import_file(write(tmp_path, CHAIN), batch_size=2, fail_after=1)
    assert scalar("SELECT position FROM checkpoints") == 2
    assert scalar("SELECT count(*) FROM deliveries") == 2
    result = import_file(
        write(tmp_path, [LEAD | {"external_id": "43"}, *CHAIN[1:]]), resume=True
    )
    assert (result["accepted"], result["duplicate"]) == (4, 1)
    assert report(DAY, DAY)[0]["leads"] == 2


def test_concurrent_replay(tmp_path):
    path = write(tmp_path, CHAIN)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(import_file, [path, path]))
    assert sorted(result["accepted"] for result in results) == [0, 5]
    assert reconcile()["duplicate"] == 5
    assert report(DAY, DAY)[0]["nights"] == 3


def reset_example():
    # pytest fixtures run once per test, not per generated example.
    with db.engine.begin() as conn:
        conn.execute(text("TRUNCATE sources,runs CASCADE"))


@settings(max_examples=12, deadline=None)
@given(
    order=st.permutations(range(5)),
    copies=st.lists(st.integers(0, 4), max_size=30),
    extra_payments=st.integers(0, 10),
)
def test_permutation_duplicates_and_additional_payments(order, copies, extra_payments):
    reset_example()
    with TemporaryDirectory() as folder:
        import_file(write(folder, CHAIN[:4]))
        expected = report(DAY, NEXT)
        reset_example()
        rows = [CHAIN[i] for i in [*order, *copies]]
        rows.extend(LATER | {"external_id": f"X{i}"} for i in range(extra_payments))
        path = write(folder, rows)
        stats = import_file(path)
        assert stats["duplicate"] == len(copies)
        assert report(DAY, NEXT) == expected
        assert import_file(path)["duplicate"] == len(rows)
        assert report(DAY, NEXT) == expected


@settings(max_examples=8, deadline=None)
@given(size=st.integers(1, 4), order=st.permutations(range(5)))
def test_recovery_equivalent_to_uninterrupted_run(size, order):
    reset_example()
    with TemporaryDirectory() as folder:
        path = write(folder, [CHAIN[i] for i in order])
        import_file(path)
        expected = report(DAY, NEXT)
        reset_example()
        with pytest.raises(InjectedFailure):
            import_file(path, batch_size=size, fail_after=1)
        assert scalar("SELECT position FROM checkpoints") == size
        result = import_file(path, resume=True)
        assert result["accepted"] == len(CHAIN) - size
        assert report(DAY, NEXT) == expected
        assert reconcile()["received"] == len(CHAIN)


@settings(max_examples=8, deadline=None)
@given(accounts=st.lists(st.integers(1, 100), min_size=2, max_size=5, unique=True))
def test_id_scope_across_accounts_and_sources(accounts):
    reset_example()
    with TemporaryDirectory() as folder:
        rows = [row | {"account": str(a)} for a in accounts for row in CHAIN[:3]]
        rows.extend(
            row | {"source": "web", "account": str(accounts[0])} for row in CHAIN
        )
        rows.append(FIRST | {"account": str(accounts[-1])})
        import_file(write(folder, rows))
        groups = report(DAY, DAY, "account")
        assert len(groups) == len(accounts) + 1
        assert all(g["leads"] == g["bookings"] == 1 for g in groups)
        sold = {(g["source"], g["account"]) for g in groups if g["nights"]}
        assert sold == {("vk", str(accounts[-1])), ("web", str(accounts[0]))}
        assert {r["source"]: r["leads"] for r in report(DAY, DAY, "source")} == {
            "vk": len(accounts),
            "web": 1,
        }


def test_reconcile_identifies_wrong_metric_and_rejects_bad_calendar(tmp_path):
    import_file(write(tmp_path, CHAIN))
    reference = dict(
        day=str(DAY),
        leads=1,
        bookings=1,
        prepayments=1,
        nights=4,
        converted=1,
        conversion=100,
        cancellations=0,
    )
    assert reconcile()["differences"] is None
    assert reconcile([reference])["differences"] == [
        dict(day=str(DAY), metric="nights", expected=4, actual=3)
    ]
    with pytest.raises(ValueError):
        reconcile([reference, reference])
    with pytest.raises(ValueError):
        reconcile([reference, reference | {"day": "2026-12-22"}])


def test_csv_account_round_trip(tmp_path):
    import_file(write(tmp_path, [row | {"source": "сайт"} for row in CHAIN]))
    content = csv_report(report(DAY, NEXT, "account"))
    first, second = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    assert (first["source"], first["account"], first["nights"]) == ("сайт", "1", "3")
    assert (second["day"], second["nights"]) == (str(NEXT), "0")


def test_failed_first_batch_and_resume_at_eof(tmp_path):
    path = write(tmp_path, CHAIN)
    with pytest.raises(InjectedFailure):
        import_file(path, fail_after=0)
    assert scalar("SELECT status FROM runs") == "failed"
    assert scalar("SELECT count(*) FROM checkpoints") == 0
    assert reconcile()["received"] == 0
    assert import_file(path, resume=True)["accepted"] == len(CHAIN)
    replay = import_file(path, resume=True)
    assert replay["start_line"] == replay["position"] == len(CHAIN)
    assert replay["received"] == 0


def test_invalid_period_cannot_mutate_existing_state(tmp_path):
    path = write(tmp_path, CHAIN)
    with pytest.raises(ValueError):
        import_file(path, start=NEXT, end=DAY)
    with pytest.raises(ValueError):
        report(NEXT, DAY)
    with pytest.raises(ValueError):
        report(DAY, DAY, account="1")
    with pytest.raises(ValueError):
        funnel(DAY, DAY, account="1")
    assert scalar("SELECT count(*) FROM runs") == 0


def test_owner_filters_match_period_totals(tmp_path):
    rows = [
        VISIT,
        LEAD,
        BOOK,
        FIRST | {"occurred_at": "2026-12-21T20:59:00Z"},
        LEAD | {"source": "site", "account": "3", "external_id": "F1", "parent": None},
        LEAD | {"external_id": "43", "occurred_at": "2026-12-20T19:02:00Z"},
        BOOK | {"external_id": "B3", "parent": "43"},
        CANCEL | {"external_id": "C3", "parent": "B3"},
    ]
    import_file(write(tmp_path, rows))
    stats = totals(report(DAY, NEXT))
    assert (stats["leads"], stats["converted"], stats["conversion"]) == (
        3,
        1,
        Decimal("33.33"),
    )
    assert (stats["prepayments"], stats["cancellations"]) == (1, 1)
    assert funnel(DAY, DAY)["converted"] == 1
    assert report(DAY, DAY)[0]["prepayments"] == 0
    paid_next = report(NEXT, NEXT)[0]
    assert (paid_next["leads"], paid_next["prepayments"], paid_next["nights"]) == (
        0,
        1,
        3,
    )
    site = totals(report(DAY, NEXT, source="site"))
    assert (site["leads"], site["prepayments"], site["conversion"]) == (1, 0, 0)
    vk = totals(report(DAY, NEXT, source="vk", account="1"))
    assert (vk["leads"], vk["prepayments"], vk["nights"], vk["cancellations"]) == (
        2,
        1,
        3,
        1,
    )
    grouped = {
        row["source"]: row for row in breakdown(report(DAY, NEXT, "source"), "source")
    }
    assert grouped["vk"]["leads"] == 2
    assert grouped["site"]["conversion"] == 0
    empty = totals(report(date(2026, 1, 1), date(2026, 1, 31)))
    assert empty["leads"] == empty["prepayments"] == 0
    assert funnel(date(2026, 1, 1), date(2026, 1, 31))["leads"] == 0
    assert default_period() == (date(2026, 12, 1), date(2026, 12, 31))
    assert funnel(DAY, DAY, "vk", "1")["converted"] == 1
