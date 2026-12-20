import os
from pathlib import Path
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[1]
engine = create_engine(
    os.getenv("DATABASE_URL", "postgresql+psycopg:///hospitality"), pool_pre_ping=True
)
