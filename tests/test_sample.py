from datetime import date
from pathlib import Path
from app.importer import import_file
from app.analytics import report


def test_sample(tmp_path):
    sample = Path("data/sample.jsonl")
    reverse = tmp_path / "reverse"
    reverse.write_bytes(b"\n".join(reversed(sample.read_bytes().splitlines())))
    d = date(2026, 12, 20)
    for path in (reverse, sample, sample):
        import_file(path)
        row = report(d, d)[0]
        print(row)
        assert [
            row[k]
            for k in ("leads", "prepayments", "nights", "bookings", "cancellations")
        ] == [3, 1, 2, 2, 1]


def test_arrival_and_ambiguous_json(tmp_path):
    from app.analytics import query

    path = tmp_path / "events"
    raw = Path("data/sample.jsonl").read_bytes()
    path.write_bytes(raw + raw.replace(b'"v": 1', b'"v": 2,"v": 1'))
    assert import_file(path)["invalid"] == 11
    rows = query("SELECT line FROM events ORDER BY received_at,line")
    assert [r["line"] for r in rows] == [1, 3, 4, 5, 6, 7, 9, 10, 11]
