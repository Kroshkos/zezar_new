"""Traceability: §16.2 KB-01..15, ACP-01..16, DL-15 (MVP-3 only)."""

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from test_i2 import V, add, create, grant, ok
from test_i4 import stamp, team

from app.db import engine
from app.kanban_rules import automatic, next_tick
from app.scheduler import run_due, scan
from app.schema_001 import audit, tenant
from app.schema_003 import notice
from app.schema_005 import dilts_session, plan, report


def day(n=0):
    return (datetime.now(timezone.utc).date() + timedelta(days=n)).isoformat()


def row(c, p, id):
    return next(x for x in ok(c.get(p))["items"] if x["id"] == id)


def enable(c, p):
    return ok(
        c.patch(p, json=dict(version=ok(c.get(p))["version"], kanban_enabled=True))
    )


def fixture(client, *, assignee="u", start=None, end=None, member_role="ws_editor"):
    a, u = client("a"), client("u")
    grant(client, member_role)
    p = create(a)
    s = add(a, p, start=day(-3), end=day(10))
    t = add(a, p, "task", s["id"], start=day(-3), end=day(9))
    x = add(
        a,
        p,
        "activity",
        t["id"],
        None,
        start=start or day(-2),
        end=end or day(8),
        assignee_id=assignee,
        cost_plan=12345678,
    )
    m = add(a, p, "milestone", x["id"], None, start=day(4), end=day(4))
    return a, u, p, s["id"], t["id"], x["id"], m["id"]


def submit(a, u, p, x):
    card = p + "/cards/" + x
    r = row(a, p, x)
    if r["kanban_stage"] == "implementation":
        r = ok(
            u.post(
                card + "/transition", json=dict(version=r["version"], stage="reporting")
            )
        )
    return ok(
        u.post(
            card + "/report", json=dict(version=r["version"], text="Результат выполнен")
        )
    )["card"]


def reject(a, p, x, v, n=3):
    return ok(
        a.post(
            p + "/cards/" + x + "/reject",
            json=dict(version=v, shift_days=n, reason="Требуется исправление"),
        )
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "stage,today,expected",
    [
        ("planned", "2030-01-08", []),  # KB-01
        ("planned", "2030-01-09", ["initiation"]),  # KB-02
        ("initiation", "2030-01-10", ["implementation"]),  # KB-03
        ("implementation", "2030-01-19", ["reporting"]),  # KB-04
        (
            "planned",
            "2030-01-21",
            ["initiation", "implementation", "reporting", "card_overdue"],
        ),  # KB-05
    ],
)
def test_kb_auto(stage, today, expected):
    r = dict(
        kanban_stage=stage,
        status="not_started",
        start="2030-01-10",
        end="2030-01-20",
        fact_start=None,
        fact_end=None,
        overdue=False,
    )
    assert [
        v.get("kanban_stage", e) for e, v in automatic(r, date.fromisoformat(today))
    ] == expected
    r["start"] = None
    assert automatic(r, date.fromisoformat(today)) == []


@pytest.mark.unit
def test_kb06_timezone():
    from zoneinfo import ZoneInfo

    at = datetime(2030, 1, 1, 21, 4, tzinfo=timezone.utc)
    assert next_tick(at.astimezone(ZoneInfo("Europe/Moscow"))) == date(2030, 1, 1)
    assert next_tick(
        (at + timedelta(minutes=1)).astimezone(ZoneInfo("Europe/Moscow"))
    ) == date(2030, 1, 2)


@pytest.mark.api
def test_kb05_10_scheduler_catchup(client):
    a, u, p, s, t, x, m = fixture(client, start="2090-01-10", end="2090-01-12")
    enable(a, p)
    assert row(a, p, x)["kanban_stage"] == "planned"
    assert scan("a", date(2090, 1, 9)) == 1
    assert row(a, p, x)["kanban_stage"] == "initiation"
    assert scan("a", date(2090, 1, 10)) == 1
    assert row(a, p, x)["fact_start"] == "2090-01-10"
    assert scan("a", date(2090, 1, 13)) == 1
    r = row(a, p, x)
    assert r["kanban_stage"] == "reporting" and r["overdue"]
    with engine.connect() as db:
        old = db.scalar(
            select(notice.c.id).where(notice.c.event_type == "card_overdue")
        )
    assert scan("a", date(2090, 1, 13)) == 0
    assert row(a, p, x)["version"] == r["version"]
    with engine.connect() as db:
        assert db.scalars(
            select(notice.c.id).where(notice.c.event_type == "card_overdue")
        ).all() == [old]
    # Scheduler applies organization TZ, not host TZ.
    with engine.begin() as db:
        db.execute(
            tenant.update()
            .where(tenant.c.id == "a")
            .values(timezone="Asia/Vladivostok")
        )
    assert run_due(datetime(2090, 1, 13, 16, tzinfo=timezone.utc)) == 0


@pytest.mark.api
def test_kb07_09_11_14(client):
    a, u, p, s, t, x, m = fixture(client)
    assert not ok(a.get(p + "/board"))["enabled"]
    assert u.patch(p, json=dict(V, kanban_enabled=True)).status_code == 403
    enable(a, p)
    b = ok(a.get(p + "/board"))
    assert b["stages"] == ["initiation", "implementation", "reporting", "acceptance"]
    assert len(b["cards"]) == 1 and b["cards"][0]["id"] == x  # KB-12
    assert [r["id"] for r in b["cards"][0]["milestones"]] == [m]  # KB-13
    assert b["cards"][0]["kanban_stage"] == "implementation"
    assert row(a, p, x)["status"] == "in_progress"
    r = row(a, p, x)
    card = p + "/cards/" + x
    assert (
        a.patch(
            p + "/items/" + x + "/status",
            json=dict(version=r["version"], status="done"),
        ).status_code
        == 422
    )
    assert (
        a.request(
            "DELETE", p + "/items/" + x, json=dict(version=r["version"])
        ).status_code
        == 422
    )
    assert (
        u.post(
            card + "/transition", json=dict(version=r["version"], stage="done")
        ).status_code
        == 422
    )
    assert (
        a.post(
            card + "/transition", json=dict(version=r["version"], stage="reporting")
        ).status_code
        == 403
    )
    r = ok(
        u.post(card + "/transition", json=dict(version=r["version"], stage="reporting"))
    )
    assert (
        u.post(
            card + "/report", json=dict(version=r["version"], text="   ")
        ).status_code
        == 422
    )
    assert (
        u.post(
            card + "/report", json=dict(version=r["version"] - 1, text="ok")
        ).status_code
        == 409
    )
    assert (
        u.patch(
            p + "/board/settings", json=dict(V, scope="workspace", show_done=True)
        ).status_code
        == 403
    )
    ok(a.patch(p + "/board/settings", json=dict(V, scope="workspace", show_done=True)))
    assert "done" in ok(u.get(p + "/board"))["stages"]
    ok(
        u.patch(
            p + "/board/settings",
            json=dict(V, scope="personal", show_done=False, show_planned=True),
        )
    )
    assert (
        "planned" in ok(u.get(p + "/board"))["stages"]
        and "done" not in ok(u.get(p + "/board"))["stages"]
    )
    assert "done" in ok(a.get(p + "/board"))["stages"]
    assert (
        u.patch(
            p + "/board/settings", json=dict(V, scope="personal", show_done=True)
        ).status_code
        == 409
    )


@pytest.mark.iso
def test_kb15_budget_and_guest(client):
    a, u, p, s, t, x, m = fixture(client, assignee="a", member_role="ws_guest")
    enable(a, p)
    j = ok(u.get(p + "/board"))
    assert "cost_plan" not in str(j) and "12345678" not in str(j)
    assert "assignee_id" not in j["cards"][0]
    r = submit(a, a, p, x)
    assert (
        u.post(
            p + "/cards/" + x + "/accept", json=dict(version=r["version"])
        ).status_code
        == 403
    )
    assert "author_id" not in ok(u.get(p + "/cards/" + x + "/report"))["items"][0]


@pytest.mark.api
def test_acp01_04_13(client):
    a, u, p, s, t, x, m = fixture(client)
    enable(a, p)
    r = submit(a, u, p, x)
    q = ok(a.get("acceptance/queue"))
    assert q["total"] == 1 and q["items"][0]["id"] == x
    assert client("b").get("acceptance/queue").json()["total"] == 0
    assert u.get("acceptance/queue").status_code == 403
    c = p + "/cards/" + x
    for actor in (u, client("o")):
        assert (
            actor.post(c + "/accept", json=dict(version=r["version"])).status_code
            == 403
        )
        assert (
            actor.post(
                c + "/reject",
                json=dict(version=r["version"], shift_days=1, reason="Причина"),
            ).status_code
            == 403
        )
    for invalid in [
        dict(reason="Причина"),
        dict(shift_days=1),
        dict(shift_days=0, reason="Причина"),
        dict(shift_days=366, reason="Причина"),
        dict(shift_days=1, reason=" "),
    ]:
        assert (
            a.post(
                c + "/reject", json=dict(version=r["version"], **invalid)
            ).status_code
            == 422
        )
    r = ok(a.post(c + "/accept", json=dict(version=r["version"])))
    assert r["kanban_stage"] == "done" and r["status"] == "done" and r["fact_end"]
    assert ok(a.get("acceptance/queue"))["total"] == 0
    assert a.post(c + "/accept", json=dict(version=r["version"])).status_code == 422


@pytest.mark.api
def test_acp05_12_15_force(client, monkeypatch):
    monkeypatch.setenv("FEATURE_DILTS", "false")
    a, u, p, s, t, x, m = fixture(client)
    # Done milestone and an adjacent plan must not move.
    ok(a.patch(p + "/items/" + m + "/status", json=dict(V, status="done")))
    other = create(a, team(a))
    neighbor = add(a, other, start=day(-1))
    v = ok(a.post(p + "/approve", json=dict(stamp(a, p), name="Baseline")))["id"]
    enable(a, p)
    r = submit(a, u, p, x)
    before = {n["id"]: n for n in ok(a.get(p))["items"]}
    result = reject(a, p, x, r["version"])
    assert not result["blocked"]
    r = result["card"]
    assert (
        r["kanban_stage"] == "implementation"
        and r["rework_flag"]
        and r["rework_count"] == 1
    )
    after = {n["id"]: n for n in ok(a.get(p))["items"]}
    for id, n in before.items():
        new = after[id]
        for field in ("start", "end"):
            assert new[field] == (
                (date.fromisoformat(n[field]) + timedelta(days=3)).isoformat()
                if n[field] and n["status"] != "done"
                else n[field]
            )
        for field in ("fact_start", "fact_end"):
            assert new[field] == n[field]
    assert after[x]["delta_days"]["start"] == 3
    assert ok(a.get(p))["active_version_id"] == v
    assert row(a, other, neighbor["id"])["start"] == neighbor["start"]
    r = submit(a, u, p, x)
    assert reject(a, p, x, r["version"], 9)["blocked"]
    assert a.get(p).status_code == 423
    assert u.get(p + "/block").status_code == 403
    assert client("b").get(p + "/block").status_code == 404
    assert client("o").get(p + "/block").status_code == 403
    block = ok(a.get(p + "/block"))
    assert block["deadline_at"] > 0 and block["force_available"]
    assert (
        a.post(
            p + "/unblock",
            json=dict(
                version=block["version"], shift_days=2, reason="Причина", force=False
            ),
        ).status_code
        == 422
    )
    monkeypatch.setenv("FEATURE_DILTS", "true")
    req = dict(
        version=block["version"], shift_days=2, reason="Решение принято", force=True
    )
    assert a.post(p + "/unblock", json=req).status_code == 422
    monkeypatch.setenv("FEATURE_DILTS", "false")
    r = ok(a.post(p + "/unblock", json=req))["card"]
    assert (
        r["rework_count"] == 0
        and r["rework_flag"]
        and r["kanban_stage"] == "implementation"
    )
    assert row(a, p, x)["delta_days"]["start"] == 5
    history = ok(a.get(p + "/reworks"))["items"]
    assert (
        len(history) == 2
        and history[0]["led_to_block"]
        and history[0]["shift_days"] == 9
    )
    assert len(ok(a.get(p + "/cards/" + x + "/report"))["items"]) == 2
    with engine.connect() as db:
        d = db.execute(select(dilts_session)).mappings().one()
        assert d.deadline_at - d.created_at == 86400 and d.closed_at and not d.solved_at
        assert db.scalar(
            select(audit.c.id).where(audit.c.action == "plan.unblock.forced")
        )
    r = submit(a, u, p, x)
    assert not reject(a, p, x, r["version"])["blocked"]  # counter reset


BOUNDARY = [
    ("get", "/board", None),
    ("patch", "/board/settings", dict(V, scope="personal", show_done=True)),
    ("post", "/cards/fake/transition", dict(V, stage="reporting")),
    ("get", "/cards/fake/report", None),
    ("post", "/cards/fake/report", dict(V, text="text")),
    ("post", "/cards/fake/accept", V),
    ("post", "/cards/fake/reject", dict(V, shift_days=1, reason="Причина")),
    ("get", "/reworks", None),
    ("get", "", None),
    ("get", "/health", None),
    ("get", "/budget", None),
    ("patch", "", dict(V, name="План")),
    ("post", "/items", dict(name="Подцель", kind="subgoal", slot=1)),
    ("patch", "/items/fake/status", dict(V, status="done")),
    ("patch", "/items/fake/assignee", dict(V, assignee_id=None)),
    ("get", "/issues", None),
    ("get", "/versions", None),
    ("get", "/export.json", None),
    ("get", "/export.xlsx", None),
    ("get", "/export.pdf", None),
    ("post", "/copy", dict(V, revision=1, workspace_id="a")),
]


@pytest.mark.iso
@pytest.mark.parametrize("method,suffix,body", BOUNDARY)
def test_acp14_boundary(client, method, suffix, body):
    p = create(client("b"), "b")
    assert client("a").request(method, p + suffix, json=body).status_code == 404
    with engine.begin() as db:
        db.execute(
            plan.update().where(plan.c.tenant_id == "b").values(status="blocked")
        )
    assert client("b").request(method, p + suffix, json=body).status_code == 423


@pytest.mark.iso
@pytest.mark.parametrize(
    "method,path,body",
    [
        ("get", "/block", None),
        ("post", "/unblock", dict(V, shift_days=2, reason="Причина", force=True)),
    ],
)
def test_block_boundary(client, method, path, body):
    p = create(client("b"), "b")
    assert client("a").request(method, p + path, json=body).status_code == 404


@pytest.mark.api
def test_rollback_does_not_change_execution(client):
    a, u, p, s, t, x, m = fixture(client)
    old = ok(a.post(p + "/versions", json=dict(stamp(a, p), name="До исполнения")))[
        "id"
    ]
    enable(a, p)
    r = submit(a, u, p, x)
    ok(
        a.post(
            p + "/versions/" + old + "/rollback", json=dict(stamp(a, p), name="Откат")
        )
    )
    current = row(a, p, x)
    assert (
        current["kanban_stage"] == "acceptance" and current["status"] == "in_progress"
    )
    assert current["fact_start"] == r["fact_start"]


@pytest.mark.sec
def test_report_immutable_and_csrf(client):
    from sqlalchemy.exc import IntegrityError

    a, u, p, s, t, x, m = fixture(client)
    enable(a, p)
    r = submit(a, u, p, x)
    a.headers.pop("X-CSRF-Token")
    assert (
        a.post(
            p + "/cards/" + x + "/accept", json=dict(version=r["version"])
        ).status_code
        == 403
    )
    with pytest.raises(IntegrityError), engine.begin() as db:
        db.execute(report.update().values(text="changed"))
    assert len(ok(u.get(p + "/cards/" + x + "/report"))["items"]) == 1


@pytest.mark.iso
def test_report_attachments_acl_and_move(client):
    from test_i3 import post, upload

    a, u, p, s, t, x, m = fixture(client, assignee="a", member_role="ws_viewer")
    payload = dict(
        plan_id=p.split("/")[1], target_kind="item", target_id=x, body="Файл"
    )
    cm = post(a, payload)
    restricted = post(a, payload, target_field="cost_plan")
    f = ok(upload(a, cm["id"]))
    secret = ok(upload(a, restricted["id"]))
    enable(a, p)
    r = row(a, p, x)
    r = ok(
        a.post(
            p + "/cards/" + x + "/transition",
            json=dict(version=r["version"], stage="reporting"),
        )
    )
    r = ok(
        a.post(
            p + "/cards/" + x + "/report",
            json=dict(
                version=r["version"],
                text="Работа",
                attachment_ids=[f["id"], secret["id"]],
            ),
        )
    )["card"]
    url = p + "/cards/" + x + "/report"
    assert {q["id"] for q in ok(a.get(url))["items"][0]["attachments"]} == {
        f["id"],
        secret["id"],
    }
    redacted = ok(u.get(url))["items"][0]["attachments"]
    assert {q["id"] for q in redacted} == {f["id"]}
    assert u.get("attachments/" + secret["id"]).status_code == 404
    assert client("b").get(url).status_code == 404
    w = team(a)
    ok(a.post(p + "/move", json=dict(stamp(a, p), workspace_id=w)))
    assert a.get(url).is_success and a.get("attachments/" + f["id"]).is_success
    assert u.get(url).status_code == 404


@pytest.mark.perm
@pytest.mark.parametrize("role", ["ws_viewer", "ws_commenter"])
def test_assigned_readonly_cannot_submit(client, role):
    a, u, p, s, t, x, m = fixture(client, member_role=role)
    enable(a, p)
    current = row(a, p, x)
    assert (
        u.post(
            p + "/cards/" + x + "/transition",
            json=dict(version=current["version"], stage="reporting"),
        ).status_code
        == 403
    )
