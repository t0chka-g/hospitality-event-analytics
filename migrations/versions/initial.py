from alembic import op
from pathlib import Path

revision = "001"
down_revision = None


def upgrade() -> None:
    for name in ("schema", "views"):
        op.get_bind().exec_driver_sql(
            (Path(__file__).parent / f"{name}.sql").read_text()
        )


def downgrade() -> None:
    op.execute("DROP VIEW sales, pending")
    op.execute("DROP TABLE deliveries, events, checkpoints, runs, accounts, sources")
