import os
from pathlib import Path

from sqlalchemy import create_engine, event

data = Path(os.getenv("DATA_DIR", "/data"))
url = os.getenv("DATABASE_URL") or f"sqlite:///{data}/db.sqlite3"
engine = create_engine(url)
if engine.dialect.name == "sqlite":

    @event.listens_for(engine, "connect")
    def setup(db, record):
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=5000")
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA recursive_triggers=ON")
