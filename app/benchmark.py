"""A fresh PostgreSQL schema per measurement, removed even on failure."""

import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from alembic import command
from alembic.config import Config as Migration
from app.analytics import report, differences, query, REPORT
from app.db import engine
from app.generator import generate, Config
from app.importer import import_file


def benchmark() -> None:
    for size in (1000, 10000, 100000):
        schema = "bench_" + uuid4().hex
        with engine.begin() as conn:
            conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
        try:
            subprocess.run(
                [sys.executable, "-m", "app.benchmark", str(size)],
                check=True,
                env=dict(
                    os.environ,
                    PGOPTIONS=f"-c search_path={schema}",
                    BENCH_SCHEMA=schema,
                ),
            )
        finally:
            with engine.begin() as conn:
                conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")


def measure(size: int) -> None:
    if query("SELECT current_schema AS name")[0]["name"] != os.environ["BENCH_SCHEMA"]:
        raise RuntimeError("Нужна изолированная схема")
    command.upgrade(Migration("alembic.ini"), "head")
    cfg = Config(leads=size)
    with TemporaryDirectory() as folder:
        reference = generate(Path(folder), cfg)
        file = Path(folder) / "duplicates.jsonl"
        t = perf_counter()
        first = import_file(file)
        t1 = perf_counter()
        replay = import_file(file)
        t2 = perf_counter()
        actual = report(cfg.start, cfg.end)
        t3 = perf_counter()
        diff = differences(reference, actual)
        count = first["received"]
        print(
            json.dumps(
                dict(
                    leads=size,
                    events=count,
                    unique=first["accepted"],
                    initial=t1 - t,
                    replay=t2 - t1,
                    rate=count / (t1 - t),
                    replay_rate=count / (t2 - t1),
                    sql=t3 - t2,
                    differences=len(diff),
                )
            ),
            flush=True,
        )
        if diff or replay["duplicate"] != count:
            raise RuntimeError("Расхождение при проверке")
        plan = query(
            "EXPLAIN (ANALYZE, BUFFERS) " + REPORT,
            start=cfg.start,
            end=cfg.end,
            grouping="all",
        )
        Path(f"plan-{size}.txt").write_text(
            "\n".join(row["QUERY PLAN"] for row in plan) + "\n"
        )


if __name__ == "__main__":
    measure(int(sys.argv[1]))
