import os
from contextlib import ExitStack
import pytest
from sqlalchemy import text


@pytest.fixture(scope="session", autouse=True)
def database():
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    with ExitStack() as stack:
        url = os.getenv("TEST_DATABASE_URL")
        if url:
            from sqlalchemy.engine import make_url

            if not (make_url(url).database or "").endswith("test"):
                raise ValueError("Нужна одноразовая БД с суффиксом test")
        if not url:
            from testcontainers.postgres import PostgresContainer

            url = stack.enter_context(
                PostgresContainer("postgres:17-alpine", driver="psycopg")
            ).get_connection_url()
        os.environ["DATABASE_URL"] = url
        test_engine = create_engine(url)
        with pytest.MonkeyPatch.context() as mp:
            import app.db
            import app.analytics
            import app.importer

            for mod in (app.db, app.analytics, app.importer):
                mp.setattr(mod, "engine", test_engine)
            cfg = Config("alembic.ini")
            command.upgrade(cfg, "head")
            yield test_engine
            command.downgrade(cfg, "base")
            test_engine.dispose()


@pytest.fixture(autouse=True)
def clean(database):
    with database.begin() as conn:
        conn.execute(text("TRUNCATE sources,runs CASCADE"))
