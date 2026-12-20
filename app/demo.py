import os
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from app.analytics import report, totals, Row
from app.db import ROOT
from app.importer import writer, import_file, InjectedFailure
from app.generator import generate, Config

SCENARIOS = [
    "Исходное задание",
    "Массовое дублирование",
    "Обратный порядок",
    "Сбой и восстановление",
    "Конфликт данных",
    "1 000 заявок",
    "10 000 заявок",
]
DEMO = os.getenv("DEMO_MODE") == "1"


def reset() -> None:
    if not DEMO:
        raise PermissionError
    with writer() as conn:
        conn.exec_driver_sql(
            "TRUNCATE deliveries,events,accounts,sources,checkpoints,runs"
        )
        conn.commit()


def scenario(index: int) -> tuple[list[Row], Row, list[Row]]:
    if not DEMO:
        raise PermissionError
    steps = []

    def record(label: str) -> None:
        steps.append(
            {"stage": label, **totals(report(date(2026, 12, 1), date(2026, 12, 31)))}
        )

    record("До")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        path = folder / "scenario.jsonl"
        if index >= 5:
            expected = generate(folder, Config(leads=1000 if index == 5 else 10000))
            path = folder / "duplicates.jsonl"
        else:
            expected = json.loads((ROOT / "data/expected.json").read_text())
            lines = (ROOT / "data/sample.jsonl").read_bytes().splitlines(keepends=True)
            if index == 1:
                lines *= 100
            elif index == 2:
                lines.reverse()
            elif index == 4:
                lines.append(json.dumps(dict(json.loads(lines[5]), nights=7)).encode())
            path.write_bytes(b"".join(lines))
        if index == 3:
            try:
                import_file(path, batch_size=5, fail_after=1)
            except InjectedFailure:
                record("После сбоя")
        stats = import_file(path, resume=index == 3)
        record("После")
        return steps, stats, expected
