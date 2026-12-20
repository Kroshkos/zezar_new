"""G1/G7/D14/D27/D56: additional scope checks, not a renumbering of IS-01..13."""

import pytest
from sqlalchemy import select
from test_i2 import V, add, create, grant, ok
from test_i5 import enable, fixture, submit
from test_i6 import answers, blocked, state

from app.access import now
from app.db import engine
from app.schema_001 import member, session
from app.schema_005 import item, plan
from app.schema_006 import answer, dilts_session, participant

# 18 plan-scoped operations from §15.1. Queue is tenant-scoped, tested separately.
OPERATIONS = [
    ("GET", "/board", None),
    ("PATCH", "/board/settings", dict(V, scope="personal", show_done=True)),
    ("POST", "/cards/{card}/transition", dict(V, stage="reporting")),
    ("GET", "/cards/{card}/report", None),
    ("POST", "/cards/{card}/report", dict(V, text="Отчёт")),
    ("POST", "/cards/{card}/accept", V),
    ("POST", "/cards/{card}/reject", dict(V, shift_days=1, reason="Доработка")),
    ("GET", "/reworks", None),
    ("GET", "/block", None),
    (
        "POST",
        "/unblock",
        dict(
            V, shift_days=1, reason="Решение", session_id="session", session_version=1
        ),
    ),
    ("GET", "/dilts", None),
    ("GET", "/dilts/my", None),
    (
        "PUT",
        "/dilts/my/levels/environment",
        dict(V, session_id="session", text="Черновик"),
    ),
    (
        "POST",
        "/dilts/my/submit",
        dict(V, session_id="session", answers=answers(), checklist_confirmed=True),
    ),
    ("GET", "/dilts/answers", None),
    ("POST", "/dilts/rerun", dict(V, session_id="session", comment="Повтор")),
    ("POST", "/block/extend", dict(V, session_id="session")),
    (
        "POST",
        "/block/participants/u/exclude",
        dict(V, session_id="session", reason="Причина"),
    ),
]


def material_state():
    with engine.connect() as db:
        return tuple(
            tuple(db.execute(select(t)).all())
            for t in (plan, item, dilts_session, participant, answer)
        )


@pytest.mark.iso
@pytest.mark.parametrize("method,path,body", OPERATIONS)
@pytest.mark.parametrize("boundary", ["foreign_tenant", "revoked_workspace"])
def test_execution_scope(client, method, path, body, boundary):
    a, u, p, card, _ = blocked(client)
    sid = state(a, p)["session_id"]
    request = dict(body or {})
    if "session_id" in request:
        request["session_id"] = sid
    if boundary == "revoked_workspace":
        with engine.begin() as db:
            db.execute(
                member.delete().where(
                    member.c.tenant_id == "a", member.c.account_id == "u"
                )
            )
        actor = u
    else:
        actor = client("b")
    before = material_state()
    r = actor.request(
        method, p + path.format(card=card), json=request if body else None
    )
    assert r.status_code == 404, r.text
    assert material_state() == before


@pytest.mark.iso
def test_queue_tenant_scope(client):
    a, u, p, _, _, card, _ = fixture(client)
    enable(a, p)
    submit(a, u, p, card)
    own = ok(a.get("acceptance/queue"))
    assert any(r["id"] == card for r in own["items"])
    foreign = ok(client("b").get("acceptance/queue"))
    assert foreign["total"] == 0


@pytest.mark.iso
def test_read_snapshot_no_stale_acl(client):
    a, u = client("a"), client("u")
    grant(client, can_edit_budget=True)
    p = create(a)
    add(a, p, cost_plan=13791223)
    # Force read-only path (rather than session renewal) and warm both plan caches.
    with engine.begin() as db:
        db.execute(session.update().values(expires_at=now() + 2592000))
    assert "13791223" in a.get(p).text
    assert "13791223" in u.get(p).text
    with engine.begin() as db:
        db.execute(
            member.update()
            .where(member.c.tenant_id == "a", member.c.account_id == "u")
            .values(can_edit_budget=False)
        )
    result = ok(u.get(p))
    assert "13791223" not in str(result) and "cost_plan" not in str(result)
    with engine.begin() as db:
        db.execute(
            member.delete().where(member.c.tenant_id == "a", member.c.account_id == "u")
        )
    assert u.get(p).status_code == 404
    assert "13791223" in a.get(p).text
    with engine.begin() as db:
        db.execute(
            session.update().where(session.c.account_id == "a").values(revoked_at=now())
        )
    assert a.get(p).status_code == 401


@pytest.mark.unit
def test_sqlite_writer_fifo_and_exception_release():
    from threading import Thread
    from time import monotonic, sleep

    from app.access import FairWriterLock

    lock = FairWriterLock()
    calls = []

    def writer(label):
        with lock:
            calls.append(label)

    with lock:
        threads = []
        for label in ("request-1", "request-2", "scheduler"):
            t = Thread(target=writer, args=(label,))
            t.start()
            threads.append(t)
            deadline = monotonic() + 2
            while True:
                with lock.condition:
                    if len(lock.waiting) == len(threads) + 1:
                        break
                assert monotonic() < deadline
                sleep(0.001)
        assert not calls
    for t in threads:
        t.join(2)
        assert not t.is_alive()
    assert calls == ["request-1", "request-2", "scheduler"]
    with pytest.raises(RuntimeError), lock:
        raise RuntimeError("Rollback")
    with lock:
        assert len(lock.waiting) == 1


@pytest.mark.iso
def test_solved_pool_cannot_be_compared_after_exclusion(client):
    from test_i6 import send, version

    a, u, p, _, _ = blocked(client)
    send(a, p, "Первый независимый ответ на вопросы о целях команды ")
    send(u, p, "Другой независимый ответ о результатах команды ")
    solved = state(a, p)
    first = state(a, p, "/dilts/answers")
    assert len(first["entries"]) == 12
    r = a.post(
        p + "/block/participants/u/exclude",
        json=dict(version(solved), reason="Исключить после решения"),
    )
    assert r.status_code == 422
    second = state(a, p, "/dilts/answers")
    assert sorted((x["level"], x["text"]) for x in first["entries"]) == sorted(
        (x["level"], x["text"]) for x in second["entries"]
    )
