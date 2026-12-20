import hashlib
import json
import logging
from contextlib import contextmanager
from collections.abc import Iterator
from sqlalchemy import text
from datetime import date
from pathlib import Path
from uuid import uuid4, UUID
from typing import Any
from sqlalchemy import Connection
from pydantic import ValidationError
from app.domain import Event, MOSCOW
from app.db import engine, ROOT

LOAD = (ROOT / "sql/import.sql").read_text()


def unique_keys(items: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("Повтор ключа JSON")
    return values


def batch(
    conn: Connection,
    run: UUID,
    offset: int,
    lines: list[bytes],
    start: date | None,
    end: date | None,
) -> None:
    conn.exec_driver_sql("""CREATE TEMP TABLE stage(
        run_id uuid,line bigint,payload bytea,source text, account text,kind text,
        external_id text,parent text,nights int,occurred_at timestamptz,outcome text,error text,received_at timestamptz DEFAULT clock_timestamp()
    ) ON COMMIT DROP""")
    driver = conn.connection.driver_connection
    assert driver is not None
    with (
        driver.cursor() as cur,
        cur.copy(
            "COPY stage(run_id,line,payload,source,account,kind,external_id,parent,nights,occurred_at,outcome,error) FROM STDIN"
        ) as copy,
    ):
        for i, line in enumerate(lines, offset + 1):
            prefix = (run, i, line)
            try:
                e = Event.model_validate(
                    json.loads(line.decode(), object_pairs_hook=unique_keys)
                )
            except (ValueError, RecursionError) as exc:
                copy.write_row(
                    (
                        *prefix,
                        *([None] * 7),
                        "invalid",
                        exc.json(include_input=False, include_url=False)
                        if isinstance(exc, ValidationError)
                        else str(exc),
                    )
                )
                continue
            day = e.occurred_at.astimezone(MOSCOW).date()
            if (start and day < start) or (end and day > end):
                copy.write_row((*prefix, *([None] * 7), "skipped", None))
                continue
            copy.write_row(
                (
                    *prefix,
                    e.source,
                    e.account,
                    e.kind,
                    e.external_id,
                    e.parent,
                    e.nights,
                    e.occurred_at,
                    None,
                    None,
                )
            )
    if len(lines) >= 1000:
        conn.exec_driver_sql("ANALYZE stage")
    conn.exec_driver_sql(LOAD)


@contextmanager
def writer() -> Iterator[Connection]:
    with engine.connect() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_lock(192812)")
        conn.commit()
        try:
            yield conn
        finally:
            conn.rollback()
            if not conn.invalidated:
                conn.exec_driver_sql("SELECT pg_advisory_unlock(192812)")
                conn.commit()


class InjectedFailure(RuntimeError):
    pass


def import_file(
    path: Path,
    *,
    resume: bool = False,
    dry_run: bool = False,
    batch_size: int = 10000,
    fail_after: int | None = None,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    if batch_size < 1 or (start and end and start > end):
        raise ValueError("Проверьте размер пакета и период")
    data = path.read_bytes()
    dataset = f"{hashlib.sha256(data).hexdigest()}:{start}:{end}"
    lines = data.split(b"\n")
    if not lines[-1]:
        lines.pop()
    run = uuid4()
    with writer() as conn:
        conn.exec_driver_sql(
            "UPDATE runs SET status='interrupted' WHERE status='running'"
        )
        offset = 0
        if resume:
            offset = (
                conn.exec_driver_sql(
                    "SELECT position FROM checkpoints WHERE dataset=%s", (dataset,)
                ).scalar_one_or_none()
                or 0
            )
        conn.exec_driver_sql(
            """INSERT INTO runs(id,dataset,status,start_line,filename)
            VALUES (%s,%s,'running',%s,%s)""",
            (run, dataset, offset, path.name),
        )
        if not dry_run:
            conn.commit()
        try:
            for index, pos in enumerate(range(offset, len(lines), batch_size)):
                chunk = lines[pos : pos + batch_size]
                batch(conn, run, pos, chunk, start, end)
                conn.exec_driver_sql(
                    """INSERT INTO checkpoints VALUES (%s,%s,%s)
                  ON CONFLICT(dataset) DO UPDATE SET position=excluded.position, run_id=excluded.run_id""",
                    (dataset, pos + len(chunk), run),
                )
                if index == fail_after:
                    raise InjectedFailure("Сбой перед фиксацией пакета")
                if not dry_run:
                    conn.commit()
                else:
                    conn.exec_driver_sql("DROP TABLE stage")
            conn.exec_driver_sql(
                "UPDATE runs SET status='done',finished_at=clock_timestamp() WHERE id=%s",
                (run,),
            )
            stats = dict(
                conn.execute(
                    text("""SELECT count(*) received,
                count(*) FILTER(WHERE outcome='accepted') accepted,
                count(*) FILTER(WHERE outcome='duplicate') duplicate,
                count(*) FILTER(WHERE outcome='conflict') conflict,
                count(*) FILTER(WHERE outcome='invalid') invalid,
                count(*) FILTER(WHERE outcome='skipped') skipped
                FROM deliveries WHERE run_id=:run"""),
                    {"run": run},
                )
                .mappings()
                .one()
            )
            if not dry_run and stats["accepted"] >= 1000:
                conn.exec_driver_sql("ANALYZE events")
            stats.update(
                id=str(run),
                dataset=dataset,
                position=len(lines),
                start_line=offset,
                dry_run=dry_run,
            )
            if dry_run:
                conn.rollback()
            else:
                conn.commit()
            logging.info(json.dumps(stats))
            return stats
        except Exception:
            conn.rollback()
            if not dry_run:
                conn.exec_driver_sql(
                    "UPDATE runs SET status='failed',finished_at=clock_timestamp() WHERE id=%s",
                    (run,),
                )
                conn.commit()
            logging.error(json.dumps({"failed": str(run), "dataset": dataset}))
            raise
