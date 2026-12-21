"""Approved supplement to D12, D16, D25, D56, D61 and C6."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_ui4 import browser_login as browser_login_fixture

from app.access import one
from app.db import engine
from app.main import app
from app.passwords import attempts
from app.schema_001 import account, audit, member, org
from app.schema_007 import credential

browser_login = browser_login_fixture

TEMP = "temporary-Pass!12"
NEW = "my-own-password!23"
RESET = "another-temporary!34"


@pytest.fixture(autouse=True)
def clear_attempts():
    attempts.clear()
    yield
    attempts.clear()


def create(client, **kw):
    return client("o").post(
        "operator/local-accounts",
        json=dict(
            tenant_id="a",
            org_role="org_member",
            login="Employee",
            display_name="Employee",
            password=TEMP,
        )
        | kw,
    )


def anonymous():
    return TestClient(app, base_url="https://test/api/v1/")


def login(c, password=TEMP, name="EMPLOYEE"):
    csrf = c.get("auth/password/csrf").json()["csrf_token"]
    return c.post(
        "auth/password/login",
        json={"login": name, "password": password},
        headers={"X-CSRF-Token": csrf},
    )


def auth(c):
    m = c.get("me")
    assert m.status_code == 200, m.text
    c.headers["X-CSRF-Token"] = m.json()["csrf_token"]
    return m.json()


@pytest.mark.api
@pytest.mark.perm
def test_create_and_first_login(client):
    res = create(client)
    assert res.status_code == 201, res.text
    aid = res.json()["id"]
    assert create(client, login="employee").status_code == 409
    with engine.connect() as db:
        cred = one(db, credential, id=aid)
        assert cred.password_hash.startswith("$argon2id$")
        assert TEMP not in cred.password_hash
        assert one(db, account, id=aid).email == ""
        assert one(db, org, tenant_id="a", account_id=aid).org_role == "org_member"
        assert not one(db, member, tenant_id="a", account_id=aid)
        assert TEMP not in str(db.execute(select(audit)).all())
    c = anonymous()
    assert login(c).json()["password_change_required"]
    assert auth(c)["tenant_id"] is None
    for path in ["orgs", "workspaces", "auth/sessions", "notifications"]:
        assert c.get(path).status_code == 403, path
    assert c.post("orgs/switch", json={"tenant_id": "a"}).status_code == 403
    assert (
        c.post(
            "auth/password/change",
            json={"current_password": TEMP, "new_password": TEMP},
        ).status_code
        == 422
    )
    assert (
        c.post(
            "auth/password/change",
            json={"current_password": "wrong", "new_password": NEW},
        ).status_code
        == 403
    )
    before = c.cookies.get("__Host-session")
    assert (
        c.post(
            "auth/password/change", json={"current_password": TEMP, "new_password": NEW}
        ).status_code
        == 200
    )
    assert c.cookies.get("__Host-session") != before
    assert not auth(c)["password_change_required"]
    assert c.get("orgs/current").json()["id"] == "a"
    assert c.get("workspaces").json()["items"] == []
    assert login(anonymous()).status_code == 401
    assert login(anonymous(), NEW).status_code == 200


@pytest.mark.sec
@pytest.mark.iso
def test_operator_reset_and_permissions(client):
    r = create(client, tenant_id="b", org_role="org_manager")
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    assert client("a").get("operator/local-accounts").status_code == 403
    assert (
        client("a")
        .post(
            "operator/local-accounts",
            json={
                "tenant_id": "a",
                "org_role": "org_admin",
                "login": "another",
                "display_name": "A",
                "password": TEMP,
            },
        )
        .status_code
        == 403
    )
    assert (
        client("a")
        .post(
            f"operator/local-accounts/{aid}/reset-password",
            json={"version": 1, "password": RESET},
        )
        .status_code
        == 403
    )
    c = anonymous()
    assert login(c).status_code == 200
    auth(c)
    assert (
        c.post(
            "auth/password/change", json={"current_password": TEMP, "new_password": NEW}
        ).status_code
        == 200
    )
    auth(c)
    other = anonymous()
    assert login(other, NEW).status_code == 200
    auth(other)
    op = client("o")
    row = op.get("operator/local-accounts?q=EMP").json()["items"][0]
    assert set(row) == {"id", "login", "display_name", "version", "must_change"}
    path = f"operator/local-accounts/{aid}/reset-password"
    assert op.post(path, json={"version": 1, "password": RESET}).status_code == 409
    assert (
        op.post(path, json={"version": row["version"], "password": RESET}).status_code
        == 200
    )
    assert c.get("me").status_code == other.get("me").status_code == 401
    assert login(anonymous(), NEW).status_code == 401
    d = anonymous()
    assert login(d, RESET).json()["password_change_required"]
    auth(d)
    assert d.get("orgs").status_code == 403
    assert (
        d.post(
            "auth/password/change",
            json={"current_password": RESET, "new_password": NEW},
        ).status_code
        == 200
    )
    auth(d)
    assert d.get("orgs/current").json()["id"] == "b"
    assert d.post("orgs/switch", json={"tenant_id": "a"}).status_code == 404


@pytest.mark.sec
def test_csrf_throttling_and_yandex(client):
    assert create(client).status_code == 201
    c = anonymous()
    assert (
        c.post(
            "auth/password/login", json={"login": "employee", "password": TEMP}
        ).status_code
        == 403
    )
    for _ in range(5):
        assert login(c, "wrong").status_code == 401
    assert login(c).status_code == 429
    assert auth(client("a"))["auth_method"] == "yandex"
    assert not auth(client("a"))["password_change_required"]


@pytest.mark.e2e
def test_password_browser(client, browser_login):
    from playwright.sync_api import expect

    page = browser_login("o", start=True)
    page.get_by_text("Учётные записи · Вход по паролю", exact=True).click()
    form = page.locator(".local-form")
    form.get_by_label("Организация").select_option("a")
    form.get_by_label("Имя сотрудника").fill("Локальный сотрудник")
    form.get_by_label("Логин").fill("local-ui")
    form.get_by_label("Временный пароль").fill(TEMP)
    form.get_by_role("button", name="Создать аккаунт").click()
    expect(page.get_by_text("Создан аккаунт: local-ui", exact=False)).to_be_visible()
    page.get_by_role("button", name="Выйти", exact=True).click()
    expect(page.get_by_role("heading", name="Вход в Цезарь")).to_be_visible()
    page.get_by_label("Логин", exact=True).fill("LOCAL-UI")
    page.get_by_label("Пароль", exact=True).fill(TEMP)
    page.get_by_role("button", name="Войти", exact=True).click()
    expect(page.get_by_role("heading", name="Смените временный пароль")).to_be_visible()
    expect(page.locator("#sidebar")).to_have_count(0)
    page.reload()
    expect(page.get_by_role("heading", name="Смените временный пароль")).to_be_visible()
    page.get_by_label("Временный пароль", exact=True).fill(TEMP)
    page.get_by_label("Новый пароль", exact=True).fill(NEW)
    page.get_by_label("Повторите новый пароль", exact=True).fill(NEW)
    page.get_by_role("button", name="Сохранить пароль и продолжить").click()
    expect(page.get_by_role("heading", name="Пространства")).to_be_visible()
    expect(page.locator("#sidebar")).to_be_visible()


@pytest.mark.dr
@pytest.mark.api
def test_upgrade_006_keeps_yandex_session(tmp_path):
    import os
    import sqlite3
    import subprocess
    import sys

    file = tmp_path / "i6.sqlite"
    env = dict(
        os.environ, DATABASE_URL="sqlite:///" + str(file), DATA_DIR=str(tmp_path)
    )

    def migrate(revision):
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", revision],
            env=env,
            check=True,
            capture_output=True,
        )

    migrate("006")
    with sqlite3.connect(file) as db:
        db.execute(
            "INSERT INTO account(id,version,yandex_sub,email,display_name,status,operator) VALUES('y',1,'123','y@test','Y','active',0)"
        )
        db.execute(
            "INSERT INTO session(id,version,account_id,digest,csrf_token,expires_at) VALUES('s',1,'y','existing-digest','existing-csrf',9999999999)"
        )
    migrate("head")
    migrate("head")
    with sqlite3.connect(file) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "007",
        )
        assert db.execute(
            "SELECT yandex_sub,email FROM account WHERE id='y'"
        ).fetchone() == ("123", "y@test")
        assert db.execute(
            "SELECT digest,csrf_token FROM session WHERE id='s'"
        ).fetchone() == ("existing-digest", "existing-csrf")
        assert db.execute("SELECT count(*) FROM local_credential").fetchone() == (0,)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
