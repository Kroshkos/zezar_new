import os
import sqlite3
import tempfile
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

os.environ.pop("TELEGRAM_BOT_TOKEN", None)
tmp = tempfile.TemporaryDirectory()
os.environ.update(
    DATA_DIR=tmp.name,
    CAESAR_HARADA_ONLY="false",
    BACKUP_WORKER="false",
    KANBAN_WORKER="false",
    DILTS_WORKER="false",
    DATABASE_URL="sqlite:///" + tmp.name + "/test.sqlite",
    SESSION_SECRET="test-only",
    YANDEX_CLIENT_ID="test",
    YANDEX_REDIRECT_URI="https://test/auth/yandex/callback",
    OPERATOR_EMAIL="op@test",
)
from app.access import digest, now
from app.db import engine
from app.main import app
from app.schema_001 import account, member, org, session, tenant, ws

command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture(autouse=True)
def seed():
    engine.dispose()
    clean = Path(tmp.name) / "clean"
    file = Path(tmp.name) / "test.sqlite"
    # Use SQLite's backup API rather than replacing the database/WAL files
    # underneath open connections (TestClient background threads).
    if not clean.exists():
        with sqlite3.connect(file) as source, sqlite3.connect(clean) as snapshot:
            source.backup(snapshot)
    with sqlite3.connect(clean) as snapshot, sqlite3.connect(file) as target:
        snapshot.backup(target)
    with engine.begin() as db:
        for x in ["a", "b", "u", "p", "o"]:
            db.execute(
                account.insert().values(
                    id=x,
                    email=x + "@test",
                    display_name=x,
                    yandex_sub=x,
                    status="active",
                    operator=x == "o",
                )
            )
        for t in "ab":
            db.execute(tenant.insert().values(id=t, tenant_id=t, name=t))
            db.execute(
                org.insert().values(
                    tenant_id=t, account_id=t, status="active", org_role="org_admin"
                )
            )
            db.execute(
                ws.insert().values(
                    tenant_id=t, id=t, type="sandbox", name=t, created_by=t
                )
            )
            db.execute(
                member.insert().values(
                    tenant_id=t, account_id=t, workspace_id=t, ws_role="ws_manager"
                )
            )
        db.execute(
            org.insert().values(
                tenant_id="a", account_id="u", status="active", org_role="org_manager"
            )
        )
        db.execute(org.insert().values(tenant_id="b", account_id="p", status="pending"))
        for x in "abupo":
            db.execute(
                session.insert().values(
                    id=x,
                    digest=digest(x),
                    tenant_id={"u": "a", "o": "a", "p": None}.get(x, x),
                    account_id=x,
                    csrf_token=x,
                    expires_at=now() + 600,
                )
            )


@pytest.fixture
def client():
    def make(x):
        c = TestClient(app, base_url="https://test/api/v1/")
        c.cookies.set("__Host-session", x, domain="test.local", path="/")
        c.headers["X-CSRF-Token"] = x
        return c

    return make
