import pytest
from sqlalchemy import select

from app.db import engine
from app.domain import amount, followers, graph, health, progress
from app.schema_001 import org
from app.schema_002 import dep, plan

V = {"version": 1}


def ok(r):
    assert r.is_success, r.text
    return r.json()


def create(c, w="a"):
    return (
        "plans/" + ok(c.post("workspaces/" + w + "/plans", json={"name": "План"}))["id"]
    )


def add(c, url, kind="subgoal", parent=None, slot=0, **kw):
    b = dict(kind=kind, name=kind, parent_id=parent, slot=slot, **kw)
    if kind == "milestone":
        b["milestone_type"] = "final"
    return ok(c.post(url + "/items", json=b))


def tree(c, url):
    s = add(c, url)
    t = add(c, url, "task", s["id"])
    a = add(c, url, "activity", t["id"], None)
    m = add(c, url, "milestone", a["id"], None)
    return [x["id"] for x in (s, t, a, m)]


def grant(client, role="ws_editor", **kw):
    with engine.begin() as db:
        db.execute(
            org.update().where(org.c.account_id == "u").values(org_role="org_member")
        )
    return ok(
        client("a").post(
            "workspaces/a/members", json=dict(account_id="u", ws_role=role, **kw)
        )
    )


@pytest.mark.unit
def test_core():
    edges = [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")]
    assert followers("a", graph("abcd", edges)) == set("bcd")
    with pytest.raises(ValueError):
        graph("abcd", edges + [("d", "a")])
    assert progress("a", "p", 1, ())[0] == 0
    assert (
        amount(
            dict(cost_type="recurring", cost_fact=251, recurrence_count=3), "cost_fact"
        )
        == 753
    )


@pytest.mark.unit
def test_dates():
    nodes = {
        k: dict(
            id=k, parent_id=None, status="done", start="2026-01-01", end="2026-01-01"
        )
        for k in "abc"
    }
    nodes["a"]["end"] = "2026-01-03"
    nodes["b"]["parent_id"] = "a"
    nodes["b"]["end"] = "2026-01-04"
    h = health(nodes, [("a", "b"), ("b", "a"), ("a", "c")], [], [])
    assert h["outside"] == ["b"] and h["conflicts"] == [
        dict(predecessor="a", successor="c")
    ]
    nodes["c"]["start"] = "2026-01-03"
    assert not health(nodes, [("a", "c")], [], [])["conflicts"]


@pytest.mark.api
def test_matrix(client):
    c = client("a")
    p = create(c)
    assert c.post("workspaces/a/plans", json={"name": "x"}).status_code == 409
    for i in range(8):
        s = add(c, p, slot=i)
        for j in range(8):
            add(c, p, "task", s["id"], j)
    assert (
        c.post(
            p + "/items", json=dict(kind="task", name="9", parent_id=s["id"], slot=0)
        ).status_code
        == 422
    )
    assert (
        c.post(p + "/items", json=dict(kind="subgoal", name="9", slot=0)).status_code
        == 422
    )
    assert len(ok(c.get(p))["items"]) == 72


@pytest.mark.api
def test_progress(client):
    c = client("a")
    p = create(c)
    s, t, a, m = tree(c, p)
    b = add(c, p, "activity", t, None)["id"]

    def status(x, value, **kw):
        return c.patch(p + "/items/" + x + "/status", json=dict(V, status=value, **kw))

    assert status(m, "blocked", reason="   ").status_code == 422
    assert ok(status(m, "done"))["fact_end"]
    ok(status(a, "blocked", reason="причина"))
    assert ok(status(b, "in_progress"))["fact_start"]
    assert ok(c.get(p))["progress"] == 75
    assert ok(c.get(p + "/health"))["blocked"] == [a]
    assert c.delete(p + "/items/" + t).status_code == 422
    assert c.request("DELETE", p + "/items/" + t, json=V).status_code == 409
    ok(c.request("DELETE", p + "/items/" + m, json={"version": 2}))
    assert ok(c.get(p))["progress"] == 25


@pytest.mark.api
def test_deps(client):
    c = client("a")
    p = create(c)
    a, b, d = [
        add(
            c, p, slot=i, start="2026-02-01", end="2026-02-03", fact_start="2026-01-01"
        )["id"]
        for i in range(3)
    ]
    base = p + "/items/"

    def link(x, y):
        return c.put(base + x + "/deps", json=dict(V, depends_on=[y]))

    ok(link(b, a))
    ok(link(d, b))
    assert link(a, d).status_code == 422
    assert len(ok(c.get(p + "/health"))["conflicts"]) == 2
    assert (
        c.post(base + a + "/shift", json=dict(V, days=-2, followers={d: 1})).status_code
        == 409
    )
    rows = ok(c.post(base + a + "/shift", json=dict(V, days=-2, followers={d: 2})))
    assert [x["start"] for x in rows] == ["2026-01-30"] * 2 and rows[0][
        "fact_start"
    ] == "2026-01-01"
    assert (
        c.patch(base + a, json=dict(version=2, start="2026-02-30")).status_code == 422
    )
    assert (
        c.patch(base + a, json=dict(version=2, start="2027-01-01")).status_code == 422
    )
    ok(c.request("DELETE", base + a, json={"version": 2}))
    assert len(ok(c.get(p))["dependencies"]) == 1
    with engine.connect() as db:
        assert db.scalar(select(dep.c.deleted_at).where(dep.c.depends_on_id == a))


@pytest.mark.api
def test_issues(client):
    c = client("a")
    p = create(c)
    *_, m = tree(c, p)
    i = ok(
        c.post(
            p + "/issues", json={"name": "Риск", "severity": "high", "owner_id": "a"}
        )
    )["id"]

    def uncovered():
        return ok(c.get(p + "/health"))["uncovered"]

    assert uncovered() == [i]
    ok(c.put(p + "/coverage", json=dict(V, milestone_id=m, issue_ids=[i])))
    assert not uncovered()
    ok(c.put(p + "/coverage", json=dict(version=2, milestone_id=m, issue_ids=[])))
    assert uncovered() == [i]
    ok(c.patch(p + "/issues/" + i, json=dict(V, status="resolved")))
    assert not uncovered()


@pytest.mark.perm
def test_budget(client):
    c = client("a")
    p = create(c)
    grant(client, sections=["subgoals"])
    u = client("u")
    a = add(
        c,
        p,
        cost_plan=1234567,
        cost_fact=50,
        cost_type="recurring",
        recurrence_count=3,
        recurrence_period="month",
    )
    path = p + "/items/" + a["id"]
    assert ok(c.get(p + "/budget"))["planned"] == 3703701
    assert u.get(p + "/budget").status_code == 403
    assert u.patch(path, json=dict(V, cost_plan=1)).status_code == 403
    assert u.patch(path, json=dict(V, start="2026-01-01")).status_code == 403
    assert u.request("DELETE", path, json=V).status_code == 403
    assert c.patch(path, json=dict(V, cost_plan=1.5)).status_code == 422
    ok(c.patch(path, json=dict(V, cost_plan=7654321)))
    r = u.patch(path, json=dict(V, name="z"))
    assert r.status_code == 409 and r.json()["details"]["author"] == "a"
    for res in [
        r,
        u.get(p),
        u.get(p + "/health"),
        u.patch(path, json=dict(version=2, name="z")),
    ]:
        for key in ["cost_", "recurrence_", "7654321"]:
            assert key not in res.text


@pytest.mark.perm
def test_assignment(client):
    c = client("a")
    p = create(c)
    grant(client)
    path = p + "/items/" + add(c, p)["id"] + "/assignee"
    ok(c.patch(path, json=dict(V, assignee_id="u")))
    w = "workspaces/a/members/u"
    assert c.request("DELETE", w, json=V).status_code == 409
    assert c.patch(w, json=dict(V, ws_role="ws_guest")).status_code == 409
    assert c.request("DELETE", "orgs/current/members/u", json=V).status_code == 409
    ok(c.patch(path, json=dict(version=2, assignee_id=None)))
    risk = ok(
        c.post(p + "/issues", json=dict(name="Поставки", owner_id="u", severity="low"))
    )
    assert c.request("DELETE", w, json=V).status_code == 409
    ok(c.request("DELETE", p + "/issues/" + risk["id"], json=V))
    ok(c.patch(w, json=dict(V, ws_role="ws_guest")))
    assert c.patch(path, json=dict(version=3, assignee_id="u")).status_code == 422


ROUTES = [
    ("get", "", None),
    ("patch", "", dict(V, name="x")),
    ("get", "/health", None),
    ("get", "/budget", None),
    ("post", "/items", dict(name="x", kind="subgoal", slot=2)),
    ("patch", "/items/i", dict(V, name="x")),
    ("delete", "/items/i", V),
    ("patch", "/items/i/status", dict(V, status="done")),
    ("patch", "/items/i/assignee", dict(V, assignee_id=None)),
    ("put", "/items/i/deps", dict(V, depends_on=[])),
    ("post", "/items/i/shift", dict(V, days=2)),
    ("get", "/issues", None),
    ("post", "/issues", dict(name="x", severity="high")),
    ("patch", "/issues/i", dict(V, status="resolved")),
    ("delete", "/issues/i", V),
    ("put", "/coverage", dict(V, milestone_id="i", issue_ids=[])),
]


@pytest.mark.iso
@pytest.mark.parametrize("method,path,payload", ROUTES)
def test_plan_boundary(client, method, path, payload):
    url = create(client("b"), "b")
    assert client("a").request(method, url + path, json=payload).status_code == 404
    with engine.begin() as db:
        db.execute(
            plan.update().where(plan.c.tenant_id == "b").values(status="blocked")
        )
    assert client("b").request(method, url + path, json=payload).status_code == 423
    assert client("a").request(method, url + path, json=payload).status_code == 404


@pytest.mark.iso
def test_plan_lists(client):
    c = client("a")
    assert c.get("workspaces/b/plans").status_code == 404
    assert c.post("workspaces/b/plans", json={"name": "test"}).status_code == 404
    p = create(c)
    ok(c.post("workspaces/a/archive", json=V))
    assert c.get(p).is_success
    assert c.patch(p, json=dict(V, goal="x")).status_code == 403


@pytest.mark.iso
def test_same_tenant(client):
    c = client("a")
    w = ok(c.post("workspaces", json=dict(name="x", type="team")))["id"]
    a, b = create(c, w), create(c, w)
    x = add(c, a)["id"]
    y = add(c, b)["id"]
    assert c.patch(a + "/items/" + y, json=dict(V, name="x")).status_code == 404
    assert (
        c.put(a + "/items/" + x + "/deps", json=dict(V, depends_on=[y])).status_code
        == 404
    )
    assert (
        c.post(
            a + "/items", json=dict(kind="task", name="x", slot=0, parent_id=y)
        ).status_code
        == 404
    )
    assert (
        c.patch(
            a + "/items/" + x + "/assignee", json=dict(V, assignee_id="b")
        ).status_code
        == 404
    )
    assert (
        c.post(
            a + "/issues", json=dict(name="x", severity="high", owner_id="b")
        ).status_code
        == 404
    )


@pytest.mark.api
def test_real_upgrade(tmp_path):
    import os
    import sqlite3
    import subprocess
    import sys

    file = tmp_path / "old.sqlite"
    env = dict(os.environ, DATABASE_URL="sqlite:///" + str(file))

    def upgrade(rev):
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", rev], env=env, check=True
        )

    upgrade("001")
    with sqlite3.connect(file) as db:
        db.execute(
            "INSERT INTO tenant(id,tenant_id,name,version) VALUES('kept','kept','Тест',1)"
        )
        db.execute(
            "INSERT INTO workspace(id,tenant_id,name,version,type,created_by) VALUES('x','kept','Пространство',1,'team','a')"
        )
    upgrade("head")
    upgrade("head")
    with sqlite3.connect(file) as db:
        assert db.execute("SELECT name FROM workspace").fetchone()[0] == "Пространство"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "011"
        )
        assert db.execute("SELECT count(*) FROM plan_item").fetchone()[0] == 0


@pytest.mark.perm
def test_gantt_only(client):
    c = client("a")
    p = create(c)
    grant(client, sections=["gantt"])
    x = add(c, p)["id"]
    u = client("u")
    url = p + "/items/" + x
    assert u.post("workspaces/a/plans", json={"name": "x"}).status_code == 403
    assert u.patch(url, json=dict(V, name="y", start="2026-05-01")).status_code == 403
    assert u.patch(url + "/status", json=dict(V, status="done")).status_code == 403
    assert u.patch(url, json=dict(V, start="2026-05-01")).is_success
    result = c.patch(url, json=dict(V, start="2026-05-02"))
    assert result.status_code == 409
    assert result.json()["details"]["author"] == "u"
    assert result.json()["details"]["current"]["start"] == "2026-05-01"


@pytest.mark.api
def test_no_slot_limit_for_activity(client):
    c = client("a")
    p = create(c)
    s, t, a, m = tree(c, p)
    for _ in range(9):
        add(c, p, "activity", t, None)
        add(c, p, "milestone", a, None)
    assert len(ok(c.get(p))["items"]) == 22
    assert (
        c.post(
            p + "/items", json=dict(kind="task", name="x", parent_id=s, slot=0)
        ).status_code
        == 422
    )
    assert (
        c.post(
            p + "/items", json=dict(kind="task", name="x", parent_id=a, slot=1)
        ).status_code
        == 422
    )
    assert (
        c.post(
            p + "/items", json=dict(kind="milestone", name="x", parent_id=a)
        ).status_code
        == 422
    )


@pytest.mark.perm
def test_budget_only(client):
    c = client("a")
    u = client("u")
    grant(client, can_edit_budget=True)
    p = create(c)
    url = p + "/items/" + add(c, p)["id"]
    assert u.patch(url, json=dict(V, cost_plan=0, name="x")).status_code == 403
    assert u.patch(url, json=dict(V, cost_type="recurring")).status_code == 422
    ok(
        u.patch(
            url,
            json=dict(
                V,
                cost_plan=101,
                cost_fact=90,
                cost_type="recurring",
                recurrence_count=3,
                recurrence_period="week",
            ),
        )
    )
    assert ok(u.get(p + "/budget"))["actual"] == 270
    assert c.patch(url, json=dict(V, cost_type="one_time")).status_code == 409
    assert ok(c.get(p + "/budget"))["planned"] == 303
    assert (
        u.patch(
            url,
            json=dict(
                version=2,
                cost_type="one_time",
                recurrence_count=None,
                recurrence_period=None,
            ),
        ).status_code
        == 200
    )


@pytest.mark.api
def test_health_edge_cases(client):
    c = client("a")
    p = create(c)
    a = add(c, p, start="2026-01-02")
    b = add(c, p, slot=1, start="2026-01-01")
    c1 = add(c, p, "task", a["id"], start="2026-01-01")
    for x in (b, c1):
        ok(c.put(p + "/items/" + x["id"] + "/deps", json=dict(V, depends_on=[a["id"]])))
    h = ok(c.get(p + "/health"))
    assert h["conflicts"] == [{"predecessor": a["id"], "successor": b["id"]}]
    assert h["outside"] == [c1["id"]]
