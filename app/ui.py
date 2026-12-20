import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import pandas as pd
import altair as alt
import streamlit as st
from app.analytics import (
    query,
    trace,
    funnel,
    totals,
    report,
    Row,
    csv_report,
    reconcile,
)
from app.demo import DEMO, SCENARIOS, reset, scenario
from app.importer import import_file

st.set_page_config(page_title="На Краю Земли · Аналитика", layout="wide")
names = dict(
    day="Дата",
    source="Источник",
    account="Кабинет",
    leads="Заявки",
    bookings="Брони",
    prepayments="Первые предоплаты",
    nights="Домо-ночи",
    converted="Заявки с оплатой",
    conversion="Конверсия, %",
    cancellations="Отмены до оплаты",
    step="Этап",
    parent="Связь",
    reason="Причина",
    external_id="Внешний ID",
    occurred_at="Событие, МСК",
    received_at="Получено, МСК",
    duplicate="Дубли",
    conflict="Конфликты",
    invalid="Ошибки",
    received="Получено",
    accepted="Принято",
    skipped="Вне периода",
    pending="Без связи",
    unique="Уникальных",
    line="Строка",
    outcome="Результат",
    stage="Этап",
    filename="Файл",
    status="Статус",
    position="Позиция",
    started_at="Начало",
    finished_at="Конец",
    error="Ошибка",
    dataset="Набор",
    kind="Тип",
    metric="Метрика",
    expected="Эталон",
    actual="Факт",
)


def table(rows: list[Row]) -> None:
    if rows:
        st.dataframe(
            pd.DataFrame(rows).dropna(axis=1, how="all").rename(columns=names),
            hide_index=True,
            width="stretch",
        )
    else:
        st.caption("Нет записей")


def summary() -> None:
    a, b, c = st.columns([1, 1, 2])
    start = a.date_input("Начало", date(2026, 12, 1), format="DD.MM.YYYY")
    end = b.date_input("Конец", date(2026, 12, 31), format="DD.MM.YYYY")
    group = c.radio("Детализация", ["Все", "Источники", "Кабинеты"], horizontal=True)
    if not isinstance(start, date) or not isinstance(end, date) or start > end:
        st.warning("Проверьте даты")
        return
    rows = report(start, end)
    stats = totals(rows)
    if not any(stats.values()):
        st.info(
            "За период нет событий в сводке. Загрузите файл в разделе «Импорт» или выберите демонстрационный сценарий."
        )
    for col, k in zip(st.columns(4), ["leads", "prepayments", "nights", "conversion"]):
        col.metric(names[k], str(stats[k]).replace(".", ","))
    st.divider()
    chart, steps = st.columns([2, 1], gap="large")
    chart.subheader("Динамика по дням")
    frame = pd.DataFrame(rows)[["day", "leads", "prepayments", "nights"]].rename(
        columns=names
    )
    frame["Дата"] = pd.to_datetime(frame["Дата"])
    series = frame.melt(id_vars="Дата", var_name="Показатель", value_name="Значение")
    plot = (
        alt.Chart(series)
        .mark_line(point=True)
        .encode(
            x=alt.X("Дата:T", title=None, axis=alt.Axis(format="%d.%m", tickCount=8)),
            y=alt.Y("Значение:Q", title=None, axis=alt.Axis(tickMinStep=1)),
            color=alt.Color(
                "Показатель:N",
                scale=alt.Scale(range=["#63869a", "#236858", "#a66636"]),
                legend=alt.Legend(orient="bottom", title=None),
            ),
            tooltip=[
                alt.Tooltip("Дата:T", format="%d.%m.%Y"),
                "Показатель:N",
                "Значение:Q",
            ],
        )
        .properties(height=220)
    )
    chart.altair_chart(plot, width="stretch")
    steps.subheader("Воронка заявок")
    cohort = funnel(start, end)
    for k, label in zip(
        ["leads", "booked", "converted"],
        ["Всего заявок", "С бронью", "С оплаченной бронью"],
    ):
        steps.progress(
            cohort[k] / max(cohort["leads"], 1), text=f"{label} · {cohort[k]}"
        )
    steps.caption(
        "Для заявок выбранного периода учитываем брони и оплаты за все время."
    )
    data = (
        rows
        if group == "Все"
        else report(start, end, "source" if group == "Источники" else "account")
    )
    left, right = st.columns([4, 1])
    left.subheader("Дневной отчет")
    right.download_button("Скачать CSV", csv_report(data), "report.csv", "text/csv")
    table(data)


def imports() -> None:
    upload = st.file_uploader("События JSONL", type=["jsonl"])
    dry = st.checkbox("Проверить без сохранения")
    resume = st.checkbox("Продолжить с контрольной точки")
    if (
        st.button("Запустить импорт", type="primary", disabled=upload is None)
        and upload
    ):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / Path(upload.name).name
            path.write_bytes(upload.getvalue())
            table([import_file(path, dry_run=dry, resume=resume)])
    st.caption("Для полного повтора запустите тот же файл с выключенным продолжением.")
    st.subheader("Последние 100 запусков")
    table(
        query("""SELECT r.filename,r.started_at,r.finished_at,r.status,r.start_line,
        count(d.line) received,count(*) FILTER(WHERE outcome='accepted') accepted,
        count(*) FILTER(WHERE outcome='duplicate') duplicate,count(*) FILTER(WHERE outcome='conflict') conflict,
        count(*) FILTER(WHERE outcome='invalid') invalid,count(*) FILTER(WHERE outcome='skipped') skipped,r.id
        FROM runs r LEFT JOIN deliveries d ON d.run_id=r.id GROUP BY r.id ORDER BY started_at DESC LIMIT 100""")
    )
    st.subheader("Контрольные точки")
    table(query("SELECT * FROM checkpoints ORDER BY position DESC"))


def demos() -> None:
    st.caption(
        "Декабрь 2026 · Сценарий добавляет данные в текущую базу. Для отдельного опыта начните с пустой базы."
    )
    choice = st.selectbox("Сценарий", SCENARIOS)
    if st.button("Выполнить", type="primary"):
        steps, stats, expected = scenario(SCENARIOS.index(choice))
        st.session_state.expected = expected
        table(steps)
        st.subheader("Последний запуск")
        table([stats])
        diff = reconcile(expected)["differences"]
        st.write(f"Расхождений с эталоном сценария за его период - {len(diff)}")
        if diff:
            table(diff)
    with st.expander("Очистка демонстрационной базы"):
        confirm = st.checkbox("Удалить все события, журнал и контрольные точки")
        if st.button("Очистить базу", disabled=not confirm) and confirm:
            reset()
            st.session_state.pop("expected", None)
            st.success("База очищена")


def journey() -> None:
    key = st.text_input("Поиск по внешнему ID заявки", placeholder="42")
    leads = query(
        """SELECT id,source,account,external_id FROM events WHERE kind='lead'
      AND strpos(external_id,:key)>0 ORDER BY occurred_at DESC,id LIMIT 100""",
        key=key,
    )
    choices = {
        f"{r['source']} / {r['account']} / {r['external_id']}": r["id"] for r in leads
    }
    if choices:
        selected = st.selectbox(
            "Источник / кабинет / заявка · до 100 совпадений", list(choices)
        )
        table(trace(choices[selected]))
    st.subheader("Ожидают связи · последние 100")
    table(
        query(
            """SELECT source,account,kind,external_id,reason FROM pending JOIN events USING(id) ORDER BY id DESC LIMIT 100"""
        )
    )


def quality() -> None:
    reference = st.file_uploader("Дневной эталон JSON", type=["json"])
    try:
        stats = reconcile(
            json.loads(reference.getvalue())
            if reference
            else st.session_state.get("expected")
        )
    except (ValueError, TypeError, KeyError, ArithmeticError):
        st.error("Проверьте формат эталона и непрерывность дат.")
        return
    diff = stats.pop("differences")
    entities = stats.pop("entities")
    table([stats])
    st.caption("Уникальные события по типу")
    table([entities])
    if diff is None:
        st.caption("Эталон не выбран. Сравнение не выполнялось.")
    else:
        st.write(
            f"Расхождения за даты эталона ({'файл' if reference else 'последний сценарий'}) - {len(diff)}"
        )
        if diff:
            table(diff)
    st.subheader("Журнал доставок")
    filters = {
        "Конфликты": "conflict",
        "Ошибки": "invalid",
        "Без связи": "pending",
        "Дубли": "duplicate",
        "Принятые": "accepted",
        "Вне периода": "skipped",
    }
    status = filters[st.radio("Категория", list(filters), horizontal=True)]
    records = query(
        """SELECT d.run_id,d.line,d.outcome,d.error,p.reason,d.payload,orig.payload original
        FROM deliveries d LEFT JOIN pending p ON p.id=d.event_id
        LEFT JOIN events e ON e.id=d.event_id LEFT JOIN deliveries orig ON orig.run_id=e.run_id AND orig.line=e.line
        WHERE d.outcome=:status OR (:status='pending' AND p.id IS NOT NULL AND d.outcome='accepted')
        ORDER BY d.received_at DESC LIMIT 100""",
        status=status,
    )
    table(
        [
            {k: v for k, v in r.items() if k not in ("payload", "original")}
            for r in records
        ]
    )
    if records:
        i = st.selectbox(
            "Доставка из последних 100",
            range(len(records)),
            format_func=lambda j: f"{records[j]['run_id']} · {records[j]['line']}",
        )
        st.code(records[i]["payload"].decode(errors="replace"), language="json")
        if status == "conflict":
            st.caption("Принятая версия")
            st.code(records[i]["original"].decode(), language="json")


st.sidebar.header("На Краю Земли")
st.sidebar.caption("Глэмпинг  /  Москва · UTC+3")
pages = {"Сводка": summary, "Импорт": imports}
if DEMO:
    pages["Сценарии"] = demos
pages.update({"Путь клиента": journey, "Качество данных": quality})
page = st.sidebar.radio("Раздел", list(pages))
if DEMO:
    st.sidebar.divider()
    st.sidebar.caption("Демонстрационный режим · Только синтетические данные")
st.title(page)
pages[page]()
