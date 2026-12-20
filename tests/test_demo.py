import pytest
from app import demo
from app.analytics import reconcile, trace, query


def test_controls(monkeypatch):
    monkeypatch.setattr(demo, "DEMO", False)
    with pytest.raises(PermissionError):
        demo.reset()
    with pytest.raises(PermissionError):
        demo.scenario(3)


@pytest.mark.parametrize("index", range(6))
def test_demo(index, monkeypatch):
    monkeypatch.setattr(demo, "DEMO", True)
    steps, stats, expected = demo.scenario(index)
    assert steps[0]["leads"] == 0
    assert steps[-1]["leads"] == (1000 if index == 5 else 3)
    assert stats["conflict"] == int(index == 4)
    if index == 3:
        assert steps[1]["prepayments"] == 0 and stats["start_line"] == 5
    assert reconcile(expected)["differences"] == []
    if index == 0:
        lead = query("SELECT id FROM events WHERE kind='lead' AND account='1'")[0]["id"]
        assert [r["step"] for r in trace(lead)] == [
            "Заявка",
            "Бронь",
            "Первая оплата",
            "Доплата",
        ]
    demo.reset()
    assert reconcile()["received"] == 0


def test_streamlit(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(demo, "DEMO", True)
    ui = AppTest.from_file("app/ui.py", default_timeout=45).run()
    assert not ui.exception
    ui.sidebar.radio[0].set_value("Сценарии").run()
    ui.button[0].click().run()
    assert not ui.exception
    ui.sidebar.radio[0].set_value("Сводка").run()
    assert [m.value for m in ui.metric][:3] == ["3", "1", "2"]
    for page in ("Импорт", "Путь клиента", "Качество данных"):
        ui.sidebar.radio[0].set_value(page).run()
        assert not ui.exception
