"""Fresh-volume guard. Refuses legacy schema before Alembic touches it."""

import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from .db import engine
from .harada_acl import clean


def validate(names, marker):
    if names and ("deployment_edition" not in names or marker != "harada-clean"):
        raise RuntimeError(
            "Цезарь Харада: подключите новый пустой том /data. Старый том не мигрируется."
        )


def prepare():
    if clean():
        if engine.dialect.name == "sqlite" and engine.url.database not in (
            None,
            ":memory:",
        ):
            path = Path(engine.url.database).resolve()
            if path.exists() and path.stat().st_size:
                with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
                    names = {
                        r[0]
                        for r in db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )
                    }
                    marker = None
                    if "deployment_edition" in names:
                        r = db.execute(
                            "SELECT name FROM deployment_edition WHERE id='edition'"
                        ).fetchone()
                        marker = r[0] if r else None
                    validate(names, marker)
        else:
            with engine.connect() as db:
                names = inspect(db).get_table_names()
                marker = (
                    db.scalar(
                        text("SELECT name FROM deployment_edition WHERE id='edition'")
                    )
                    if "deployment_edition" in names
                    else None
                )
                validate(names, marker)
    command.upgrade(Config("alembic.ini"), "head")


if __name__ == "__main__":
    prepare()
