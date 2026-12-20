import io

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy.exc import IntegrityError
from test_i2 import V, add, create, grant, ok, tree
from test_i3 import post, upload

from app.db import engine
from app.schema_001 import account
from app.schema_002 import plan
from app.schema_004 import version


def stamp(c, p):
    return {k: ok(c.get(p))[k] for k in ("version", "revision")}


def team(c, name="Цель"):
    return ok(c.post("workspaces", json=dict(name=name, type="team")))["id"]


@pytest.mark.api
def test_versions(client):
    a = client("a")
    p = create(a)
    x = add(a, p, start="2026-09-10", cost_plan=12345, cost_fact=15000)
    path = p + "/items/" + x["id"]
    v = ok(a.post(p + "/approve", json=dict(stamp(a, p), name="Первый baseline")))["id"]
    ok(a.patch(path, json=dict(V, start="2026-09-11", cost_plan=99999)))
    d = ok(a.get(p))
    assert d["items"][0]["delta_days"]["start"] == 1
    assert ok(a.get(p + "/budget"))["delta"] == 2655
    v2 = ok(a.post(p + "/versions", json=dict(stamp(a, p), name="Второй")))["id"]
    diff = ok(a.get(p + "/versions/diff", params={"left": v, "right": v2}))["changes"]
    assert diff[0]["fields"]["cost_plan"]["after"] == 99999
    grant(client, "ws_viewer", export=True)
    u = client("u")
    for url in [p + "/versions/" + v, p + "/versions/diff?left=" + v + "&right=" + v2]:
        assert "cost_plan" not in u.get(url).text and "12345" not in u.get(url).text
    assert u.post(p + "/approve", json=dict(stamp(a, p), name="нет")).status_code == 403
    ok(a.post(p + "/versions/" + v + "/rollback", json=dict(stamp(a, p), name="Откат")))
    assert ok(a.get(p))["active_version_id"] == v
    assert ok(a.get(p))["items"][0]["cost_plan"] == 12345
    assert ok(a.get(p + "/versions"))["total"] == 4
    with pytest.raises(IntegrityError), engine.begin() as db:
        db.execute(version.update().values(name="x"))


@pytest.mark.api
def test_import_export(client):
    a = client("a")
    p = create(a)
    s, t, x, m = tree(a, p)
    ok(a.patch(p + "/items/" + x, json=dict(V, cost_plan=123456, cost_fact=1500)))
    ok(a.patch(p + "/items/" + x + "/assignee", json=dict(version=2, assignee_id="a")))
    risk = ok(
        a.post(p + "/issues", json=dict(name="Риск", severity="high", owner_id="a"))
    )
    ok(a.put(p + "/coverage", json=dict(V, milestone_id=m, issue_ids=[risk["id"]])))
    data = ok(a.get(p + "/export.json"))
    w = team(a)
    result = ok(a.post("import", json={"workspace_id": w, "document": data}))
    cp = "plans/" + result["plan_id"]
    assert len(ok(a.get(cp))["items"]) == 4
    assert ok(a.get(cp + "/budget"))["planned"] == 123456
    assert not result["report"]["pending"]
    assert not ok(a.get(cp + "/health"))["uncovered"]
    assert (
        a.post(
            "import", json={"workspace_id": w, "document": dict(data, schema_version=1)}
        ).status_code
        == 422
    )
    data["items"][0]["start"] = "2026-02-31"
    assert (
        a.post("import", json={"workspace_id": w, "document": data}).status_code == 422
    )
    # 8×8 duplicate slot
    data = ok(a.get(p + "/export.json"))
    r = next(i for i in data["items"] if i["kind"] == "subgoal")
    data["items"].append(dict(r, id="other"))
    assert (
        a.post("import", json={"workspace_id": w, "document": data}).status_code == 422
    )
    assert ok(a.get("workspaces/" + w + "/plans"))["total"] == 1


@pytest.mark.api
def test_map(client):
    a = client("a")
    p = create(a)
    add(a, p, assignee_id="a")
    d = ok(a.get(p + "/export.json"))
    w = team(a)
    # two exact name matches
    grant(client)
    ok(
        a.post(
            "workspaces/" + w + "/members",
            json=dict(account_id="u", ws_role="ws_editor"),
        )
    )
    with engine.begin() as db:
        db.execute(account.update().where(account.c.id == "u").values(display_name="a"))
    job = ok(a.post("import", json=dict(workspace_id=w, document=d)))
    row = job["report"]["pending"][0]
    assert row["reason"] == "ambiguous"
    assert ok(a.get("plans/" + job["plan_id"]))["items"][0]["assignee_id"] is None
    ok(
        a.post(
            "import/" + job["id"] + "/resolve",
            json=dict(V, assignments={row["id"]: "u"}),
        )
    )
    assert ok(a.get("plans/" + job["plan_id"]))["items"][0]["assignee_id"] == "u"


@pytest.mark.iso
def test_formats(client):
    a = client("a")
    p = create(a)
    add(a, p, cost_plan=87654321)
    grant(client, "ws_viewer", export=True)
    for c, visible in [(a, True), (client("u"), False)]:
        j = ok(c.get(p + "/export.json"))
        assert ("cost_plan" in j["items"][0]) == visible
        r = c.get(p + "/export.xlsx")
        assert r.is_success
        book = load_workbook(io.BytesIO(r.content))
        assert ("Смета" in book.sheetnames) == visible
        r = c.get(p + "/export.pdf")
        assert r.is_success, r.text[:200]
        pdf = "".join(
            page.extract_text() for page in PdfReader(io.BytesIO(r.content)).pages
        )
        assert ("87654321" in pdf) == visible
        assert "87654321" not in c.get("workspaces/a/search?q=87654321").text
    b = client("b")
    for path in (
        "/export.json",
        "/export.xlsx",
        "/export.pdf",
        "/versions",
        "/versions/diff?left=x&right=y",
    ):
        assert b.get(p + path).status_code == 404
    with engine.begin() as db:
        db.execute(plan.update().values(status="blocked"))
    assert a.get(p + "/export.json").status_code == 423
    assert a.get("workspaces/a/export").status_code == 423
    assert not ok(a.get("workspaces/a/search?q=subgoal"))["items"]


@pytest.mark.iso
def test_move(client):
    a = client("a")
    p = create(a)
    x = add(a, p)
    f = ok(
        upload(
            a,
            post(
                a,
                dict(
                    plan_id=p.split("/")[1],
                    target_kind="item",
                    target_id=x["id"],
                    body="тест",
                ),
            )["id"],
        )
    )
    v = ok(a.post(p + "/versions", json=dict(stamp(a, p), name="V")))
    w = team(a)
    other = client("b")
    assert (
        a.post(p + "/move", json=dict(stamp(a, p), workspace_id="b")).status_code == 404
    )
    assert (
        other.post(p + "/copy", json=dict(stamp(a, p), workspace_id="b")).status_code
        == 404
    )
    grant(client, "ws_viewer")
    u = client("u")
    assert u.get("attachments/" + f["id"]).is_success
    cp = ok(a.post(p + "/copy", json=dict(stamp(a, p), workspace_id=w)))["id"]
    assert cp != p.split("/")[1]
    assert ok(a.get("plans/" + cp))["items"][0]["id"] != x["id"]
    ok(a.post(p + "/move", json=dict(stamp(a, p), workspace_id=w)))
    assert a.get(p + "/versions/" + v["id"]).is_success
    assert a.get("attachments/" + f["id"]).is_success
    assert u.get("attachments/" + f["id"]).status_code == 404
    assert u.get(p).status_code == 404


@pytest.mark.dr
def test_backup(client, monkeypatch, tmp_path):
    from app import backup

    monkeypatch.setattr(backup, "root", tmp_path / "backups")
    a, o = client("a"), client("o")
    p = create(a)
    x = add(a, p)
    f = ok(
        upload(
            a,
            post(
                a,
                dict(
                    plan_id=p.split("/")[1],
                    target_kind="item",
                    target_id=x["id"],
                    body="бэкап",
                ),
            )["id"],
        )
    )
    assert a.post("operator/backups").status_code == 403
    b = ok(o.post("operator/backups"))
    assert a.get("operator/backups/" + b["id"] + "/download").status_code == 403
    r = o.get("operator/backups/" + b["id"] + "/download")
    assert r.is_success
    import zipfile

    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert "db.sqlite3" in z.namelist()
        assert any(x.endswith(f["id"]) for x in z.namelist())
    restored = ok(o.post("operator/backups/" + b["id"] + "/restore-test"))
    assert restored["ok"] and restored["counts"]["plan"] == 1
    assert o.get("operator/panel").is_success


@pytest.mark.iso
def test_audit_panel(client):
    a, b, o = client("a"), client("b"), client("o")
    create(a)
    create(b, "b")
    assert {r["tenant_id"] for r in ok(a.get("orgs/current/audit"))["items"]} == {"a"}
    assert a.get("operator/audit").status_code == 403
    assert a.get("operator/panel").status_code == 403
    assert a.post("operator/maintenance", json=dict(V, enabled=True)).status_code == 403
    ok(o.post("operator/maintenance", json=dict(V, enabled=True, message="Обновление")))
    assert ok(o.get("operator/panel"))["maintenance"]["enabled"]
    assert a.delete("me").status_code == 409
    grant(client, "ws_viewer")
    u = client("u")
    assert u.delete("me").is_success
    assert u.get("me").status_code == 401


@pytest.mark.iso
def test_offboard(client, monkeypatch, tmp_path):
    from app import db

    monkeypatch.setattr(db, "data", tmp_path)
    a, o = client("a"), client("o")
    p = create(a)
    grant(client, "ws_guest")
    ok(o.patch("operator/orgs/a", json=dict(V, status="archived")))
    assert list((tmp_path / "offboarding/a").glob("*.json"))
    assert a.get(p).is_success
    assert a.get("orgs/current/export").is_success
    assert a.post("workspaces/a/restore", json={"version": 2}).status_code == 403
    assert (
        a.post("invites", json={"expires_at": "2099-01-01T00:00:00Z"}).status_code
        == 403
    )
    assert client("u").get(p).status_code == 404


@pytest.mark.iso
@pytest.mark.parametrize(
    "method,suffix,payload",
    [
        ("get", "/versions", None),
        ("get", "/versions/x", None),
        ("get", "/versions/diff?left=x&right=y", None),
        ("post", "/versions", dict(V, revision=1, name="x")),
        ("post", "/approve", dict(V, revision=1, name="x")),
        ("post", "/versions/x/rollback", dict(V, revision=1, name="x")),
        ("post", "/copy", dict(V, revision=1, workspace_id="a")),
        ("post", "/move", dict(V, revision=1, workspace_id="a")),
        ("get", "/export.json", None),
        ("get", "/export.xlsx", None),
        ("get", "/export.pdf", None),
    ],
)
def test_plan_boundary(client, method, suffix, payload):
    p = create(client("b"), "b")
    assert client("a").request(method, p + suffix, json=payload).status_code == 404
    with engine.begin() as db:
        db.execute(plan.update().values(status="blocked"))
    assert client("b").request(method, p + suffix, json=payload).status_code == 423


@pytest.mark.dr
def test_restore_corruption(monkeypatch, tmp_path):
    import zipfile

    from app import backup

    monkeypatch.setattr(backup, "root", tmp_path / "backups")
    v = backup.create()
    path = backup.lookup(v["id"])
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("db.sqlite3", b"corrupt")
    with pytest.raises(RuntimeError):
        backup.test_restore(v["id"])


@pytest.mark.api
def test_import_cycle_and_foreign(client):
    a = client("a")
    p = create(a)
    x = add(a, p)
    y = add(a, p, slot=1)
    d = ok(a.get(p + "/export.json"))
    w = team(a)
    assert (
        client("b").post("import", json=dict(workspace_id=w, document=d)).status_code
        == 404
    )
    d["dependencies"] = [
        dict(item_id=x["id"], depends_on_id=y["id"]),
        dict(item_id=y["id"], depends_on_id=x["id"]),
    ]
    assert a.post("import", json=dict(workspace_id=w, document=d)).status_code == 422
    assert ok(a.get("workspaces/" + w + "/plans"))["total"] == 0
