from decimal import Decimal, ROUND_HALF_UP
import csv
import io
from calendar import monthrange
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any
from sqlalchemy import text, Connection
from app.db import engine, ROOT

REPORT = (ROOT / "sql/report.sql").read_text()
type Row = dict[str, Any]


def query(sql: str, *, conn: Connection | None = None, **params: Any) -> list[Row]:
    if conn is None:
        with engine.connect() as db:
            return query(sql, conn=db, **params)
    return [dict(row) for row in conn.execute(text(sql), params).mappings()]


def check_scope(source: str | None, account: str | None) -> None:
    if account is not None and source is None:
        raise ValueError("Кабинет задается вместе с источником")


def report(
    start: date,
    end: date,
    grouping: str = "all",
    *,
    conn: Connection | None = None,
    source: str | None = None,
    account: str | None = None,
) -> list[Row]:
    if start > end or grouping not in {"all", "source", "account"}:
        raise ValueError("Проверьте период и группировку")
    check_scope(source, account)
    return query(
        REPORT,
        conn=conn,
        start=start,
        end=end,
        grouping=grouping,
        source=source,
        account=account,
    )


def csv_report(rows: Sequence[Row]) -> bytes:
    out = io.StringIO()
    if rows:
        writer = csv.DictWriter(out, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")


COUNTS = ("leads", "bookings", "prepayments", "nights", "cancellations", "converted")


def differences(expected: list[Row], actual: list[Row]) -> list[Row]:
    reference = {str(row["day"]): row for row in expected}
    if (
        len(reference) != len(expected)
        or not reference
        or len(actual) != len(reference)
        or set(reference) != {str(row["day"]) for row in actual}
    ):
        raise ValueError("Нужна одна строка эталона на день")
    diff = []
    for row in actual:
        day = str(row["day"])
        for key in (*COUNTS, "conversion"):
            if Decimal(str(row[key])) != Decimal(str(reference[day][key])):
                diff.append(
                    dict(
                        day=day,
                        metric=key,
                        expected=reference[day][key],
                        actual=row[key],
                    )
                )
    return diff


def reconcile(expected: list[Row] | None = None) -> Row:
    with engine.connect() as conn:
        conn.execution_options(isolation_level="REPEATABLE READ")
        return snapshot(conn, expected)


def snapshot(conn: Connection, expected: list[Row] | None) -> Row:
    result = query(
        """SELECT count(*) received,
        count(*) FILTER (WHERE outcome='accepted') accepted,
        count(*) FILTER (WHERE outcome='duplicate') duplicate,
        count(*) FILTER (WHERE outcome='conflict') conflict,
        count(*) FILTER (WHERE outcome='invalid') invalid,
        count(*) FILTER (WHERE outcome='skipped') skipped,
        (SELECT count(*) FROM events) AS "unique",
        (SELECT count(*) FROM pending) AS pending FROM deliveries""",
        conn=conn,
    )[0]
    result["entities"] = {
        r["kind"]: r["n"]
        for r in query("SELECT kind,count(*) n FROM events GROUP BY kind", conn=conn)
    }
    result["differences"] = None
    if expected is not None:
        days = [date.fromisoformat(str(r["day"])) for r in expected]
        if not days or (max(days) - min(days)).days + 1 != len(set(days)):
            raise ValueError("Нужен непрерывный эталон")
        result["differences"] = differences(
            expected, report(min(days), max(days), conn=conn)
        )
    return result


def totals(rows: list[Row]) -> Row:
    result = {k: sum(r[k] for r in rows) for k in COUNTS}
    return {
        **result,
        "conversion": (
            Decimal(100 * result["converted"]) / max(result["leads"], 1)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    }


def trace(lead: int) -> list[Row]:
    return query(
        """WITH l AS (SELECT * FROM events WHERE id=:lead AND kind='lead'),
    b AS (SELECT e.* FROM events e JOIN l USING(source,account)
         WHERE e.kind='booking' AND e.parent=l.external_id),
    chain AS (
        SELECT id FROM l UNION ALL SELECT id FROM b UNION ALL
        SELECT v.id FROM events v JOIN l USING(source,account)
        WHERE v.kind='visit' AND v.external_id=l.parent UNION ALL
        SELECT p.id FROM events p JOIN b USING(source,account)
        WHERE p.kind IN ('payment','cancel') AND p.parent=b.external_id
    )
    SELECT e.source,e.account,
      CASE e.kind WHEN 'visit' THEN 'Визит' WHEN 'lead' THEN
        CASE WHEN e.parent IS NULL THEN 'Заявка' ELSE 'Форма → заявка' END
        WHEN 'booking' THEN 'Бронь' WHEN 'cancel' THEN 'Отмена'
        WHEN 'payment' THEN CASE WHEN s.payment_id=e.id THEN 'Первая оплата' ELSE 'Доплата' END END step,
      e.external_id,e.parent,e.occurred_at AT TIME ZONE 'Europe/Moscow' occurred_at,
      e.received_at AT TIME ZONE 'Europe/Moscow' received_at,e.nights,
      (SELECT count(*) FROM deliveries d WHERE d.event_id=e.id AND d.outcome='duplicate') duplicate,
      coalesce(p.reason,s.reason) reason
    FROM chain JOIN events e USING(id) LEFT JOIN pending p ON p.id=e.id
    LEFT JOIN sales s ON s.lead_id=:lead AND s.booking_id=CASE WHEN e.kind='booking' THEN e.id ELSE
       (SELECT id FROM b WHERE external_id=e.parent AND e.kind IN ('payment','cancel')) END
    ORDER BY e.occurred_at,e.external_id""",
        lead=lead,
    )


def funnel(
    start: date,
    end: date,
    source: str | None = None,
    account: str | None = None,
) -> Row:
    check_scope(source, account)
    return query(
        """SELECT count(DISTINCT l.id) leads,count(DISTINCT s.lead_id) booked,
       count(DISTINCT s.lead_id) FILTER (WHERE s.sold) converted
       FROM events l LEFT JOIN sales s ON l.id=s.lead_id
       WHERE l.kind='lead' AND (l.occurred_at AT TIME ZONE 'Europe/Moscow')::date BETWEEN :start AND :end
         AND (CAST(:source AS text) IS NULL OR l.source=:source)
         AND (CAST(:account AS text) IS NULL OR l.account=:account)""",
        start=start,
        end=end,
        source=source,
        account=account,
    )[0]


def channels() -> list[Row]:
    return query("SELECT source, account FROM accounts ORDER BY source, account")


def default_period() -> tuple[date, date]:
    last = query(
        """SELECT max((occurred_at AT TIME ZONE 'Europe/Moscow')::date) AS day
        FROM events WHERE kind IN ('lead','booking','payment','cancel')"""
    )[0]["day"]
    if last is None:
        return date(2026, 12, 1), date(2026, 12, 31)
    if isinstance(last, datetime):
        last = last.date()
    start = last.replace(day=1)
    return start, last.replace(day=monthrange(last.year, last.month)[1])


def breakdown(rows: list[Row], *keys: str) -> list[Row]:
    grouped: dict[tuple[Any, ...], Row] = {}
    for row in rows:
        key = tuple(row[name] for name in keys)
        item = grouped.setdefault(
            key, {name: row[name] for name in keys} | dict.fromkeys(COUNTS, 0)
        )
        for name in COUNTS:
            item[name] += row[name]
    result = []
    for item in grouped.values():
        if any(item[name] for name in COUNTS):
            item["conversion"] = (
                None if not item["leads"] else totals([item])["conversion"]
            )
            result.append(item)
    return result
