import pytest
from app.generator import generate, Config
from app.analytics import reconcile, report
from app.importer import import_file


@pytest.mark.parametrize("filename", ["original", "shuffled", "duplicates"])
def test_reference(tmp_path, filename):
    c = Config(leads=1000, duplicates=1, seed=13)
    expected = generate(tmp_path, c)
    stats = import_file(tmp_path / f"{filename}.jsonl", batch_size=713)
    assert stats["invalid"] == stats["conflict"] == 0
    assert stats["duplicate"] == (stats["accepted"] if filename == "duplicates" else 0)
    assert reconcile(expected)["differences"] == []
    assert sum(r["leads"] for r in report(c.start, c.end, "account")) == 1000
