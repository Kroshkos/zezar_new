"""Clean edition: map is the only source of projects, and all project data uses branch ACL."""

import os
import sqlite3
import subprocess
import sys

import pytest
from sqlalchemy import select, text
from test_i2 import add, ok
from test_i5 import day, enable, row, submit

from app.db import engine
from app.schema_001 import org
from app.schema_008 import node


@pytest.fixture
def model(client, monkeypatch):
    monkeypatch.setenv("CAESAR_HARADA_ONLY", "true")
    with engine.begin() as db:
        db.execute(text("UPDATE deployment_edition SET name='harada-clean'"))
    op = client("o")
    root = ok(op.post("harada/roots", json={"title": "Head root", "year": 2027}))["id"]

    def version(n):
        with engine.connect() as db:
            return db.scalar(select(node.c.version).where(node.c.id == n))

    def child(p, s, n):
        return ok(
            op.post(
                "harada/nodes",
                json={
                    "parent_id": p,
                    "parent_version": version(p),
                    "slot": s,
                    "title": n,
                },
            )
        )["id"]

    d1 = child(root, 1, "Direction A")
    d2 = child(root, 2, "Direction B")
    p1 = child(d1, 1, "Project A")
    p2 = child(d2, 1, "Secret project B")
    t1 = child(p1, 9, "Task nine")
    t2 = child(p2, 1, "Secret task B")
    with engine.begin() as db:
        db.execute(
            org.insert().values(
                tenant_id="a", account_id="b", status="active", org_role="org_member"
            )
        )

    def grant(a, n, r, sections=[]):
        return ok(
            op.post(
                "harada/operator/grants",
                json={"account_id": a, "node_id": n, "role": r, "sections": sections},
            )
        )

    grant("a", root, "chief")
    gu = grant("u", d1, "direction_lead")
    grant("b", p1, "project_member", ["report", "structure", "gantt"])
    a, u, b = client("a"), client("u"), client("b")
    ok(b.post("orgs/switch", json={"tenant_id": "a"}))
    link = ok(u.get(f"harada/nodes/{t1}/execution"))
    other = ok(a.get(f"harada/nodes/{t2}/execution"))
    return op, a, u, b, root, d1, p1, p2, t1, t2, link, other, gu, child, version, grant


@pytest.mark.api
@pytest.mark.iso
def test_graph_acl_and_no_legacy(client, model):
    op, a, u, b, root, d1, p1, p2, t1, t2, link, other, gu, child, version, grant = (
        model
    )
    url = "plans/" + link["plan_id"]
    secret = "plans/" + other["plan_id"]
    assert u.get(url).is_success and b.get(url).is_success
    for actor in (u, b):
        assert actor.get(secret).status_code == 404
        assert actor.get(secret + "/budget").status_code == 404
        assert actor.get(secret + "/export").status_code == 404
        assert (
            actor.get(
                "workspaces/" + other["workspace_id"] + "/search?q=Secret"
            ).status_code
            == 404
        )
        assert actor.get("harada/tree/" + root).status_code == 404
        assert actor.get("harada/nodes/" + t2 + "/execution").status_code == 404
        assert "Secret" not in str(actor.get("workspaces").json())
    assert b.get(url + "/budget").status_code == 403
    assert u.get(url + "/budget").is_success
    assert (
        op.post(
            "workspaces", json={"name": "not allowed", "type": "project"}
        ).status_code
        == 403
    )
    assert (
        u.post(
            url + "/items",
            json={
                "name": "not through legacy",
                "kind": "task",
                "slot": 1,
                "parent_id": t1,
            },
        ).status_code
        == 403
    )
    # An old unbound workspace is inaccessible even to the operator.
    assert op.get("workspaces/a").status_code == 404
    for i in range(10, 21):
        child(p1, i, "Task " + str(i))
    assert len([n for n in ok(u.get(url))["items"] if n["kind"] == "task"]) == 12
    t = row(u, url, link["item_id"])
    assert t["name"] == "Task nine"
    ok(
        u.patch(
            url + "/items/" + t["id"],
            json={"version": t["version"], "name": "Renamed", "start": "2027-01-01"},
        )
    )
    map_task = next(n for n in ok(u.get("harada/tree/" + d1))["nodes"] if n["id"] == t1)
    assert map_task["title"] == "Renamed" and map_task["start"] == "2027-01-01"
    assert op.post(
        "harada/operator/grants/" + gu["id"] + "/revoke",
        json={"version": gu["version"]},
    ).is_success
    assert u.get(url).status_code == 404


@pytest.mark.api
@pytest.mark.perm
def test_execution_and_scoped_acceptance(model):
    op, a, u, b, root, d1, p1, p2, t1, t2, link, other, *_ = model
    url = "plans/" + link["plan_id"]
    act = add(
        u,
        url,
        "activity",
        link["item_id"],
        None,
        start=day(-3),
        end=day(6),
        assignee_id="b",
        cost_plan=12345,
    )
    assert b.get(url).is_success
    assert "cost_plan" not in row(b, url, act["id"])
    enable(u, url)
    submitted = submit(u, b, url, act["id"])
    assert (
        b.post(
            url + "/cards/" + act["id"] + "/accept",
            json={"version": submitted["version"]},
        ).status_code
        == 403
    )
    assert [x["id"] for x in ok(u.get("acceptance/queue"))["items"]] == [act["id"]]
    assert (
        ok(
            u.post(
                url + "/cards/" + act["id"] + "/accept",
                json={"version": submitted["version"]},
            )
        )["kanban_stage"]
        == "done"
    )


@pytest.mark.dr
def test_fresh_volume_guard(tmp_path):
    new = tmp_path / "new.sqlite"
    env = dict(
        os.environ,
        CAESAR_HARADA_ONLY="true",
        DATABASE_URL="sqlite:///" + str(new),
        DATA_DIR=str(tmp_path),
    )
    args = [sys.executable, "-m", "app.start"]
    subprocess.run(args, env=env, check=True, capture_output=True)
    subprocess.run(args, env=env, check=True, capture_output=True)
    with sqlite3.connect(new) as db:
        assert db.execute("select name from deployment_edition").fetchone() == (
            "harada-clean",
        )
        for t in ("tenant", "account", "plan", "harada_node"):
            assert db.execute("select count(*) from " + t).fetchone() == (0,)
    old = tmp_path / "old.sqlite"
    with sqlite3.connect(old) as db:
        db.execute("create table old_data(id int)")
        db.execute("insert into old_data values(1)")
    original = old.read_bytes()
    result = subprocess.run(
        args, env={**env, "DATABASE_URL": "sqlite:///" + str(old)}, capture_output=True
    )
    assert old.read_bytes() == original
    assert not list(tmp_path.glob("old.sqlite-*"))
    assert result.returncode
    with sqlite3.connect(old) as db:
        assert db.execute("select * from old_data").fetchone() == (1,)
        assert db.execute(
            "select name from sqlite_master where type='table'"
        ).fetchall() == [("old_data",)]


@pytest.mark.iso
@pytest.mark.api
def test_block_and_dilts_new_roles(model):
    from test_i5 import reject
    from test_i6 import send, state, unlock

    op, a, u, b, root, d1, p1, p2, t1, t2, link, other, *_ = model
    url = "plans/" + link["plan_id"]
    act = add(
        u,
        url,
        "activity",
        link["item_id"],
        None,
        start=day(-3),
        end=day(6),
        assignee_id="b",
    )
    enable(u, url)
    r = submit(u, b, url, act["id"])
    assert not reject(u, url, act["id"], r["version"])["blocked"]
    r = submit(u, b, url, act["id"])
    assert reject(u, url, act["id"], r["version"])["blocked"]
    assert u.get(url).status_code == 423
    assert u.get(url + "/budget").status_code == 423
    assert u.get("harada/nodes/" + t1 + "/execution").status_code == 423
    tree = ok(u.get("harada/tree/" + d1))
    assert t1 not in str(tree) and "Task nine" not in str(tree)
    assert next(n for n in tree["nodes"] if n["id"] == p1)["blocked"]
    assert a.get("harada/export/" + root).status_code == 423
    assert b.get(url + "/block").status_code == 403
    assert u.get(url + "/block").is_success
    assert u.get("plans/" + other["plan_id"] + "/dilts").status_code == 404
    s = state(u, url)
    assert {r["account_id"] for r in s["participants"]} == {"a", "u", "b"}
    for actor in (a, u, b):
        send(actor, url)
    assert unlock(u, url, state(u, url)).is_success
    assert u.get(url).is_success


@pytest.mark.perm
def test_own_activity_and_revoke_guard(model):
    op, a, u, b, root, d1, p1, p2, t1, t2, link, other, gu, child, version, grant = (
        model
    )
    url = "plans/" + link["plan_id"]
    act = add(u, url, "activity", link["item_id"], None, assignee_id="u")
    x = row(u, url, act["id"])
    assert (
        b.patch(
            url + "/items/" + act["id"],
            json={"version": x["version"], "name": "Not mine"},
        ).status_code
        == 403
    )
    assert (
        op.post(
            "harada/operator/grants/" + gu["id"] + "/revoke",
            json={"version": gu["version"]},
        ).status_code
        == 409
    )
    r = ok(
        b.post(
            url + "/items",
            json={"kind": "activity", "parent_id": link["item_id"], "name": "Mine"},
        )
    )
    assert r["assignee_id"] == "b"
    assert b.patch(
        url + "/items/" + r["id"],
        json={"version": r["version"], "name": "Mine updated"},
    ).is_success


@pytest.mark.api
@pytest.mark.iso
def test_purchase_lines_sum_and_budget_privacy(model):
    op, a, u, b, root, d1, p1, p2, t1, t2, link, other, *_ = model
    url = "plans/" + link["plan_id"]
    act = add(u, url, "activity", link["item_id"], None, assignee_id="b")
    path = url + "/items/" + act["id"]
    purchases = [
        {"name": "Кабель закрытая смета", "amount": 125050},
        {"name": "Монтаж", "amount": 199950},
    ]
    saved = ok(u.patch(path, json={"version": act["version"], "purchases": purchases}))
    assert saved["cost_plan"] == 325000 and saved["purchases"] == purchases
    assert (
        u.patch(path, json={"version": act["version"], "purchases": []}).status_code
        == 409
    )
    assert (
        u.patch(path, json={"version": saved["version"], "cost_plan": 1}).status_code
        == 422
    )
    assert (
        u.patch(
            path,
            json={
                "version": saved["version"],
                "purchases": [{"name": " ", "amount": 10}],
            },
        ).status_code
        == 422
    )
    assert (
        b.patch(path, json={"version": saved["version"], "purchases": []}).status_code
        == 403
    )
    detail = ok(b.get(url))
    assert "purchases" not in next(x for x in detail["items"] if x["id"] == act["id"])
    assert "Кабель" not in str(detail)
    assert b.get(url + "/budget").status_code == 403
    assert ok(u.get(url + "/budget"))["planned"] == 325000
    assert "Кабель" in u.get(url + "/export.json").text
    assert "Кабель" not in b.get(url + "/export.json").text
    assert (
        "Кабель"
        not in b.get("workspaces/" + link["workspace_id"] + "/search?q=Кабель").text
    )
    cleared = ok(u.patch(path, json={"version": saved["version"], "purchases": []}))
    assert cleared["cost_plan"] == 0 and cleared["purchases"] == []


@pytest.mark.dr
def test_clean_009_upgrade_preserves_existing_cost(tmp_path):
    from sqlalchemy import create_engine

    from app.schema_001 import account, tenant, ws
    from app.schema_005 import item, plan

    file = tmp_path / "clean009.sqlite"
    env = dict(
        os.environ,
        CAESAR_HARADA_ONLY="true",
        DATABASE_URL="sqlite:///" + str(file),
        DATA_DIR=str(tmp_path),
    )
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "009"],
        env=env,
        check=True,
        capture_output=True,
    )
    e = create_engine(env["DATABASE_URL"])
    with e.begin() as db:
        db.execute(
            account.insert().values(
                id="a",
                email="a@test",
                display_name="a",
                yandex_sub="a",
                status="active",
                operator=False,
            )
        )
        db.execute(tenant.insert().values(id="t", tenant_id="t", name="Existing clean"))
        db.execute(
            ws.insert().values(
                id="w",
                tenant_id="t",
                name="Existing project",
                type="project",
                created_by="a",
            )
        )
        db.execute(
            plan.insert().values(
                id="p",
                tenant_id="t",
                workspace_id="w",
                name="Existing plan",
                author_id="a",
            )
        )
        db.execute(
            item.insert().values(
                id="i",
                tenant_id="t",
                plan_id="p",
                author_id="a",
                kind="subgoal",
                name="Existing item",
                slot=0,
                cost_plan=123456,
            )
        )
    e.dispose()
    subprocess.run(
        [sys.executable, "-m", "app.start"], env=env, check=True, capture_output=True
    )
    with sqlite3.connect(file) as db:
        assert db.execute("select version_num from alembic_version").fetchone() == (
            "010",
        )
        assert db.execute(
            "select name,cost_plan,purchases from plan_item where id='i'"
        ).fetchone() == ("Existing item", 123456, None)
        assert db.execute("select name from tenant where id='t'").fetchone() == (
            "Existing clean",
        )
        assert not db.execute("pragma foreign_key_check").fetchall()
