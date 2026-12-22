"""Additional actual tests, not new §16 case IDs."""

import pytest
from sqlalchemy import select
from test_i2 import add, create
from test_ui4 import browser_login as login_fixture

from app.db import engine
from app.schema_001 import account, org
from app.schema_008 import binding, node

browser_login = login_fixture


@pytest.fixture
def setup(client, monkeypatch):
    monkeypatch.setenv("FEATURE_HARADA_PREVIEW", "true")
    op = client("o")
    root = op.post(
        "harada/roots", json={"year": 2027, "title": "Private annual root"}
    ).json()["id"]

    def child(pid, slot, title):
        with engine.connect() as db:
            version = db.scalar(select(node.c.version).where(node.c.id == pid))
        r = op.post(
            "harada/nodes",
            json={
                "parent_id": pid,
                "parent_version": version,
                "slot": slot,
                "title": title,
            },
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    d1, d2 = child(root, 1, "Direction one"), child(root, 2, "Secret direction")
    p1, p2 = child(d1, 1, "Project one"), child(d2, 1, "Secret project")
    t1, t2 = child(p1, 1, "Task one"), child(p1, 9, "Overflow task")
    with engine.begin() as db:
        db.execute(
            org.insert().values(
                tenant_id="a", account_id="b", status="active", org_role="org_member"
            )
        )
        db.execute(
            account.insert().values(
                id="m",
                email="m@test",
                display_name="m",
                yandex_sub="m",
                status="active",
            )
        )
        db.execute(
            org.insert().values(
                tenant_id="a", account_id="m", status="active", org_role="org_member"
            )
        )

    def assign(aid, nid, role, sections=[]):
        r = op.post(
            "harada/operator/grants",
            json={
                "account_id": aid,
                "node_id": nid,
                "role": role,
                "sections": sections,
            },
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    assign("a", root, "chief")
    gid = assign("u", d1, "direction_lead")
    assign("b", p1, "project_lead")
    return op, root, d1, d2, p1, p2, t1, t2, gid, assign, child


@pytest.mark.api
@pytest.mark.iso
def test_branches(client, setup):
    op, root, d1, d2, p1, p2, t1, t2, gid, assign, child = setup
    a, u, b = client("a"), client("u"), client("b")
    # Same account is in two organisations; the selected tenant still controls access.
    assert b.get(f"harada/tree/{p1}").status_code == 404
    assert b.post("orgs/switch", json={"tenant_id": "a"}).is_success
    assert b.get(f"harada/tree/{root}").status_code == 404
    assert b.get(f"harada/tree/{p2}").status_code == 404
    data = b.get(f"harada/tree/{p1}").json()
    assert {r["id"] for r in data["nodes"]} == {p1, t1, t2}
    project = next(r for r in data["nodes"] if r["id"] == p1)
    assert project["parent_id"] is None
    assert "Secret" not in str(data) and "Private annual root" not in str(data)
    assert b.get(f"harada/export/{root}").status_code == 404
    assert u.get(f"harada/tree/{d1}").is_success
    assert u.get(f"harada/tree/{root}").status_code == 404
    assert u.get(f"harada/tree/{d2}").status_code == 404
    assert a.get(f"harada/tree/{root}").is_success
    assert len(a.get(f"harada/tree/{root}").json()["nodes"]) == 7
    assert op.post(
        f"harada/operator/grants/{gid}/revoke", json={"version": 1}
    ).is_success
    assert u.get(f"harada/tree/{d1}").status_code == 404


@pytest.mark.api
@pytest.mark.perm
def test_edit_swap_clear(client, setup):
    op, root, d1, d2, p1, p2, t1, t2, gid, assign, child = setup
    u = client("u")

    def ver(id):
        with engine.connect() as db:
            return db.scalar(select(node.c.version).where(node.c.id == id))

    assert (
        u.patch(
            f"harada/nodes/{d2}", json={"version": ver(d2), "title": "no"}
        ).status_code
        == 404
    )
    assert (
        u.post(
            "harada/nodes",
            json={
                "parent_id": t1,
                "parent_version": ver(t1),
                "slot": 1,
                "title": "no level 4",
            },
        ).status_code
        == 422
    )
    assert (
        u.patch(
            f"harada/nodes/{t1}", json={"version": ver(t1) + 1, "title": "no"}
        ).status_code
        == 409
    )
    assert u.patch(
        f"harada/nodes/{t1}",
        json={"version": ver(t1), "title": "Changed", "map_status": "готово"},
    ).is_success
    assert u.post(
        "harada/swap",
        json={
            "first_id": t1,
            "second_id": t2,
            "first_version": ver(t1),
            "second_version": ver(t2),
        },
    ).is_success
    assert u.post(f"harada/nodes/{p1}/clear", json={"version": ver(p1)}).is_success
    with engine.connect() as db:
        assert db.scalar(select(node.c.deleted_at).where(node.c.id == t1))
        assert db.scalar(select(node.c.slot).where(node.c.id == t1)) == 9
    assert u.get(f"harada/tree/{d1}").json()["nodes"][0]["id"] == d1


@pytest.mark.api
@pytest.mark.sec
def test_import_export_and_csrf(client, monkeypatch):
    op = client("o")
    assert op.get("harada/anchors").status_code == 404
    monkeypatch.setenv("FEATURE_HARADA_PREVIEW", "true")
    ref = {
        "kind": "harada-plan",
        "v": 1,
        "year": 2027,
        "root": {"t": "Year"},
        "nodes": {
            "1": {"t": "A"},
            "1.9": {"t": "P"},
            "1.9.10": {"t": "T", "l": "→ 1.9"},
        },
        "inbox": ["idea"],
        "ref": [["Date", "Text"]],
        "people": [["A", "Name"]],
    }
    assert client("a").post("harada/import", json=ref).status_code == 403
    r = op.post("harada/import", json=ref)
    assert r.status_code == 201, r.text
    data = op.get(f"harada/export/{r.json()['id']}").json()
    assert data["nodes"]["1.9.10"]["l"] == "→ 1.9"
    assert data["inbox"] == ref["inbox"]
    assert op.post("harada/import", json=ref).status_code == 409
    assert (
        op.post(
            "harada/import",
            json={**ref, "year": 2028, "nodes": {"1.2.3.4": {"t": "bad"}}},
        ).status_code
        == 422
    )
    op.headers.pop("X-CSRF-Token")
    assert (
        op.post("harada/roots", json={"year": 2028, "title": "bad"}).status_code == 403
    )


@pytest.mark.api
@pytest.mark.dr
def test_manual_binding(client, setup):
    op, root, d1, d2, p1, p2, t1, t2, gid, assign, child = setup
    a = client("a")
    url = create(a)
    sg = add(a, url)
    task = add(a, url, "task", sg["id"])
    pid = url.split("/")[-1]
    path = f"harada/operator/projects/{p1}/reconcile"
    with engine.connect() as db:
        version = db.scalar(select(node.c.version).where(node.c.id == p1))
    assert (
        op.post(
            path, json={"version": version, "plan_id": pid, "tasks": {}}
        ).status_code
        == 422
    )
    r = op.post(
        path, json={"version": version, "plan_id": pid, "tasks": {t1: task["id"]}}
    )
    assert r.status_code == 200, r.text
    assert not r.json()["execution_moved"]
    assert a.get(url).status_code == 200
    assert (
        op.post(f"harada/nodes/{p1}/clear", json={"version": version + 1}).status_code
        == 409
    )
    with engine.connect() as db:
        assert (
            db.scalar(select(binding.c.plan_id).where(binding.c.node_id == p1)) == pid
        )


@pytest.mark.perm
def test_participant_sections(client, setup):
    op, root, d1, d2, p1, p2, t1, t2, gid, assign, child = setup
    assign("u", p2, "project_member", ["gantt"])
    other = child(p2, 1, "Other task")
    u = client("u")
    data = u.get(f"harada/tree/{p2}").json()
    n = next(r for r in data["nodes"] if r["id"] == other)
    assert n["edit_sections"] == ["gantt"]
    assert (
        u.patch(
            f"harada/nodes/{other}", json={"version": n["version"], "title": "Changed"}
        ).status_code
        == 403
    )
    assert u.patch(
        f"harada/nodes/{other}",
        json={"version": n["version"], "title": "Other task", "start": "2027-01-01"},
    ).is_success
    assert u.get(f"harada/tree/{root}").status_code == 404


@pytest.mark.iso
def test_link_hidden_other_branch(client, setup):
    op, root, d1, d2, p1, p2, t1, t2, gid, assign, child = setup
    row = next(
        r for r in op.get(f"harada/tree/{root}").json()["nodes"] if r["id"] == t1
    )
    assert op.put(
        f"harada/nodes/{t1}/relations",
        json={
            "version": row["version"],
            "anchor_id": root,
            "relations": [{"target_id": p2, "kind": "related"}],
        },
    ).is_success
    u = client("u")
    data = u.get(f"harada/tree/{d1}").json()
    assert data["relations"] == [] and p2 not in str(data)


@pytest.mark.e2e
def test_harada_browser(client, setup, browser_login):
    from playwright.sync_api import expect

    page = browser_login("u", start=True)
    expect(page.locator(".h-nine")).to_be_visible()
    expect(page.locator(".h-crumb")).to_contain_text("Direction one")
    expect(page.locator(".harada")).not_to_contain_text("Private annual root")
    expect(page.locator(".harada")).not_to_contain_text("Secret project")
    page.locator(".h-card").filter(has_text="Project one").first.dblclick()
    expect(page.locator(".h-one")).to_be_visible()
    expect(page.locator(".h-over")).to_contain_text("Overflow task")
    page.locator(".h-over").get_by_role(
        "button", name="Overflow task", exact=False
    ).click()
    expect(page.locator(".h-drawer")).to_be_visible()
    expect(page.locator(".h-drawer input").first).to_have_value("Overflow task")
    expect(page.locator(".h-drawer")).not_to_contain_text("Открыть квадрат")
