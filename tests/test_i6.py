"""D85–D89, DL-01..18 and E2E-09 API acceptance."""

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from test_i2 import V, ok
from test_i4 import stamp
from test_i5 import enable, fixture, reject, row, submit

from app import dilts
from app.db import engine
from app.dilts_core import LEVELS
from app.schema_001 import account, audit, member
from app.schema_003 import notice
from app.schema_006 import answer, dilts_session, participant


def blocked(client, **kwargs):
    a, u, p, s, t, x, m = fixture(client, **kwargs)
    enable(a, p)
    worker = a if kwargs.get("assignee") == "a" else u
    r = submit(a, worker, p, x)
    assert not reject(a, p, x, r["version"])["blocked"]
    r = submit(a, worker, p, x)
    assert reject(a, p, x, r["version"])["blocked"]
    return a, u, p, x, m


def state(c, p, f="/dilts"):
    return ok(c.get(p + f))


def version(s):
    return {k: s[k] for k in ("version", "session_id")}


def answers(text="Подробное описание вклада в проект и условий работы. "):
    return [dict(level=k, text=(text * 4) + k) for k in LEVELS]


def send(c, p, text=None):
    s = state(c, p, "/dilts/my")
    return ok(
        c.post(
            p + "/dilts/my/submit",
            json=dict(
                version(s),
                answers=answers() if text is None else answers(text),
                checklist_confirmed=True,
            ),
        )
    )


def unlock(c, p, s, force=False):
    b = state(c, p, "/block")
    return c.post(
        p + "/unblock",
        json=dict(
            version=b["version"],
            session_id=s["session_id"],
            session_version=s["version"],
            shift_days=2,
            reason="Решение принято",
            force=force,
        ),
    )


@pytest.mark.api
def test_dl01_roster(client):
    a, u, p, x, m = blocked(client, assignee="a", member_role="ws_viewer")
    s = state(a, p)
    assert {r["account_id"] for r in s["participants"]} == {"a"}
    assert u.get(p + "/dilts/my").status_code == 403
    assert u.get(p + "/dilts").status_code == 403
    assert 86390 <= s["deadline_at"] - dilts.now() <= 86400


@pytest.mark.api
def test_dl02_03_04_drafts(client):
    a, u, p, x, m = blocked(client)
    s = state(u, p, "/dilts/my")
    assert s["levels"] == list(LEVELS)
    url = p + "/dilts/my/levels/environment"
    ok(u.put(url, json=dict(version(s), text="Черновик")))
    assert (
        u.put(url, json=dict(version(s), text="Потерянная правка")).status_code == 409
    )
    s = state(u, p, "/dilts/my")
    assert s["answers"] == {"environment": "Черновик"}
    payload = dict(version(s), answers=answers(), checklist_confirmed=True)
    for invalid in [
        dict(payload, checklist_confirmed=False),
        dict(payload, answers=[dict(level=k, text="Коротко") for k in LEVELS]),
        dict(payload, answers=answers()[:-1]),
        dict(payload, answers=[answers()[0]] * 6),
    ]:
        assert u.post(p + "/dilts/my/submit", json=invalid).status_code == 422
    ok(u.post(p + "/dilts/my/submit", json=payload))
    s = state(u, p, "/dilts/my")
    assert s["submitted"] and len(s["answers"]) == 6
    assert u.put(url, json=dict(version(s), text="Изменить")).status_code == 422
    assert not state(a, p)["solved"]


@pytest.mark.api
def test_dl05_06_07_reminders(client):
    a, u, p, x, m = blocked(client)
    s = state(a, p)
    start = s["deadline_at"] - 86400
    assert dilts.reminders(start + 5 * 3600) == 0
    for h in (6, 18, 23):
        assert dilts.reminders(start + h * 3600) == 1
        assert dilts.reminders(start + h * 3600) == 0
    with engine.connect() as db:
        ns = (
            db.execute(
                select(notice).where(
                    notice.c.event_type == "dilts_assigned", notice.c.account_id == "u"
                )
            )
            .mappings()
            .all()
        )
        assert {n.payload_json.get("reminder_hours") for n in ns} == {None, 6, 18, 23}
    # Notifications visible during freeze without answer text or plan contents.
    assert "dilts_assigned" in u.get("notifications").text
    assert dilts.reminders(start + 86400) == 1
    assert dilts.reminders(start + 86401) == 0
    assert "dilts_deadline_missed" in a.get("notifications").text
    assert a.get(p).status_code == 423
    s = state(a, p)
    extended = ok(a.post(p + "/block/extend", json=version(s)))
    assert extended["deadline_at"] == s["deadline_at"] + 86400
    assert a.post(p + "/block/extend", json=version(s)).status_code == 409
    assert dilts.reminders(start + 86401) == 0
    assert dilts.reminders(start + 172800) == 1
    send(u, p)
    assert a.get(p).status_code == 423


@pytest.mark.api
def test_dl08_exclude_and_empty(client):
    a, u, p, x, m = blocked(client)
    s = state(a, p)
    url = p + "/block/participants/u/exclude"
    assert a.post(url, json=dict(version(s), reason=" ")).status_code == 422
    assert u.post(url, json=dict(version(s), reason="Причина")).status_code == 403
    s = ok(a.post(url, json=dict(version(s), reason="Нет доступа к проекту")))
    assert u.get(p + "/dilts/my").status_code == 403
    assert not s["solved"]
    s = ok(
        a.post(
            p + "/block/participants/a/exclude",
            json=dict(version(s), reason="Нет обязательства"),
        )
    )
    assert s["solved"]
    assert state(a, p, "/dilts/answers")["entries"] == []
    assert unlock(a, p, s).is_success


@pytest.mark.iso
def test_dl09_10_11_12_anonymity(client):
    a, u, p, x, m = blocked(client, member_role="ws_manager")
    with engine.begin() as db:
        db.execute(
            account.update()
            .where(account.c.id == "u")
            .values(display_name="Иван Петров", email="ivan@example.org")
        )
    send(u, p, "Иван Петров ivan@example.org: уникальный текст исполнителя ")
    assert a.get(p + "/dilts/answers").status_code == 422
    progress = state(u, p)
    assert "уникальный текст" not in str(progress) and "answers" not in progress
    assert "уникальный текст" in str(state(u, p, "/dilts/my"))
    assert "уникальный текст" not in str(state(a, p, "/dilts/my"))
    assert u.get(p + "/dilts/answers").status_code == 403
    assert client("o").get(p + "/dilts/answers").status_code == 403
    send(a, p, "Отдельный текст администратора про работу в проекте ")
    pools = [state(a, p, "/dilts/answers") for _ in range(5)]
    for pool in pools:
        assert pool["authors_hidden"] and len(pool["entries"]) == 12
        assert all(set(r) == {"level", "text"} for r in pool["entries"])
        assert (
            "Иван" not in str(pool)
            and "Петров" not in str(pool)
            and "ivan@example.org" not in str(pool)
        )
    assert len({str(x["entries"]) for x in pools}) > 1
    assert "уникальный текст" not in a.get("orgs/current/audit").text
    assert "уникальный текст" not in a.get("notifications").text


@pytest.mark.iso
@pytest.mark.parametrize(
    "method,path,body",
    [
        ("get", "/dilts", None),
        ("get", "/dilts/my", None),
        ("put", "/dilts/my/levels/environment", dict(V, session_id="fake", text="x")),
        (
            "post",
            "/dilts/my/submit",
            dict(V, session_id="fake", answers=answers(), checklist_confirmed=True),
        ),
        ("get", "/dilts/answers", None),
        ("post", "/dilts/rerun", dict(V, session_id="fake", comment="повтор")),
        ("post", "/block/extend", dict(V, session_id="fake")),
        (
            "post",
            "/block/participants/u/exclude",
            dict(V, session_id="fake", reason="причина"),
        ),
    ],
)
def test_i6_boundary(client, method, path, body):
    a, u, p, x, m = blocked(client)
    assert client("b").request(method, p + path, json=body).status_code == 404


@pytest.mark.api
def test_dl13_14_16_e2e09(client):
    a, u, p, s, t, x, m = fixture(client)
    ok(a.patch(p + "/items/" + m + "/status", json=dict(V, status="done")))
    baseline = ok(a.post(p + "/approve", json=dict(stamp(a, p), name="Baseline")))["id"]
    enable(a, p)
    r = submit(a, u, p, x)
    assert "acceptance_pending" in a.get("notifications").text
    before = {n["id"]: n for n in ok(a.get(p))["items"]}
    assert not reject(a, p, x, r["version"])["blocked"]
    assert row(a, p, x)["delta_days"]["start"] == 3
    r = submit(a, u, p, x)
    assert reject(a, p, x, r["version"], 9)["blocked"]
    for path in ("", "/board", "/export.json", "/reworks", "/versions"):
        assert a.get(p + path).status_code == 423
    first = state(a, p)
    assert unlock(a, p, first).status_code == 422
    assert unlock(a, p, first, True).status_code == 422
    send(a, p)
    send(u, p)
    first = state(a, p)
    assert first["solved"]
    old = state(u, p, "/dilts/my")
    repeat = ok(
        a.post(p + "/dilts/rerun", json=dict(version(first), comment="Повтор всем"))
    )
    assert repeat["attempt"] == 2 and repeat["session_id"] != first["session_id"]
    assert not repeat["solved"] and not state(u, p, "/dilts/my")["answers"]
    assert state(u, p, "/dilts/my")["rerun_comment"] == "Повтор всем"
    assert (
        u.put(
            p + "/dilts/my/levels/environment",
            json=dict(version(old), text="Старый черновик"),
        ).status_code
        == 409
    )
    send(a, p)
    send(u, p)
    solved = state(a, p)
    assert solved["solved"]
    r = ok(unlock(a, p, solved))["card"]
    assert (
        r["rework_count"] == 0
        and r["kanban_stage"] == "implementation"
        and r["rework_flag"]
    )
    after = {n["id"]: n for n in ok(a.get(p))["items"]}
    for id, n in before.items():
        for field in ("start", "end"):
            assert after[id][field] == (
                (date.fromisoformat(n[field]) + timedelta(days=5)).isoformat()
                if n[field] and n["status"] != "done"
                else n[field]
            )
        for field in ("fact_start", "fact_end"):
            assert after[id][field] == n[field]
    assert ok(a.get(p))["active_version_id"] == baseline
    assert a.get(p + "/dilts/my").status_code == 422
    assert len(ok(a.get(p + "/reworks"))["items"]) == 2
    with engine.connect() as db:
        assert len(db.execute(select(dilts_session)).all()) == 2
        assert len(db.execute(select(answer)).all()) == 24
        assert len(db.execute(select(participant)).all()) == 4
        actions = db.scalars(select(audit.c.action)).all()
        assert (
            actions.count("card.reject") == 2
            and "plan.block" in actions
            and "dilts.rerun" in actions
            and "plan.unblock" in actions
        )
    r = submit(a, u, p, x)
    assert not reject(a, p, x, r["version"])["blocked"]


@pytest.mark.sec
def test_dl17_18_no_egress_history(client, monkeypatch):
    import socket

    a, u, p, x, m = blocked(client)

    def denied(*a, **kw):
        raise AssertionError("Unexpected network egress")

    monkeypatch.setattr(socket.socket, "connect", denied)
    send(a, p)
    send(u, p)
    assert state(a, p, "/dilts/answers")["authors_hidden"]
    with pytest.raises(IntegrityError), engine.begin() as db:
        db.execute(answer.delete())
    with pytest.raises(IntegrityError), engine.begin() as db:
        db.execute(answer.update().values(text="changed"))


@pytest.mark.iso
def test_revoked_access_and_audit(client):
    a, u, p, x, m = blocked(client)
    with engine.begin() as db:
        db.execute(
            member.delete().where(member.c.tenant_id == "a", member.c.account_id == "u")
        )
    assert u.get(p + "/dilts/my").status_code == 404
    s = state(a, p)
    assert not s["solved"]
    assert not next(r for r in s["participants"] if r["account_id"] == "u")[
        "accessible"
    ]
    ok(
        a.post(
            p + "/block/participants/u/exclude",
            json=dict(version(s), reason="Доступ отозван"),
        )
    )
    send(a, p)
    assert state(a, p)["solved"]
    assert state(a, p, "/dilts/answers")["warning"]


@pytest.mark.dr
@pytest.mark.api
def test_migration_005_blocked(client, tmp_path, monkeypatch):
    """Populate an actual 005 schema with I5 blocked plan, upgrade it in new process."""
    import os
    import sqlite3
    import subprocess
    import sys
    from contextlib import closing

    monkeypatch.setenv("FEATURE_DILTS", "false")
    a, _, p, _, _ = blocked(client)
    old = tmp_path / "old.sqlite"
    env = dict(os.environ, DATABASE_URL="sqlite:///" + str(old), DATA_DIR=str(tmp_path))

    def migrate(revision):
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", revision],
            env=env,
            check=True,
            capture_output=True,
        )

    migrate("005")
    with closing(sqlite3.connect(old)) as db:
        db.execute("ATTACH DATABASE ? AS source", (str(engine.url.database),))
        for (table,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ('alembic_version','sqlite_sequence')"
        ).fetchall():
            columns = ",".join(
                '"' + r[1] + '"'
                for r in db.execute('PRAGMA table_info("' + table + '")')
            )
            db.execute(
                f'INSERT INTO main."{table}" ({columns}) SELECT {columns} FROM source."{table}"'
            )
        sid = db.execute(
            "SELECT id FROM dilts_session WHERE closed_at IS NULL"
        ).fetchone()[0]
        db.execute(
            "UPDATE dilts_session SET deadline_at=1, created_at=0 WHERE id=?", (sid,)
        )
        db.commit()
        db.execute("DETACH DATABASE source")
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    env["FEATURE_DILTS"] = "true"
    migrate("head")
    with closing(sqlite3.connect(old)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "006",
        )
        assert db.execute(
            "SELECT deadline_at-created_at FROM dilts_session WHERE id=?", (sid,)
        ).fetchone() == (86400,)
        assert db.execute(
            "SELECT account_id FROM dilts_participant WHERE session_id=? ORDER BY account_id",
            (sid,),
        ).fetchall() == [("a",), ("u",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
