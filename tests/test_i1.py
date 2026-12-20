import pytest
from sqlalchemy.exc import IntegrityError

from app.access import one
from app.db import engine
from app.main import app
from app.rights import calculator
from app.schema_001 import audit, member

v = {"version": 1}
grant = {"ws_role": "ws_editor", "sections": ["goal"]}
future = {"expires_at": "2099-01-01T00:00:00Z"}


@pytest.mark.iso
@pytest.mark.parametrize(
    "method,path,body",
    [
        ("post", "orgs/switch", {"tenant_id": "b"}),
        ("patch", "orgs/current/members/b", dict(v, org_role="org_member")),
        ("delete", "orgs/current/members/b", v),
        ("post", "pending/p/approve", dict(v, org_role="org_member")),
        ("post", "pending/p/reject", v),
        ("get", "workspaces/b", None),
        ("post", "workspaces/b/archive", v),
        ("post", "workspaces/b/restore", v),
        ("get", "workspaces/b/members", None),
        ("post", "workspaces/b/members", dict(grant, account_id="a")),
        ("post", "workspaces/a/members", dict(grant, account_id="b")),
        ("patch", "workspaces/b/members/b", dict(grant, **v)),
        ("delete", "workspaces/b/members/b", v),
        ("post", "invites", dict(future, workspace_id="b", ws_role="ws_editor")),
        ("delete", "auth/sessions/b", None),
        ("post", "invites/invalid/accept", None),
        ("get", "operator/accounts?q=b", None),
        ("get", "operator/orgs", None),
        ("post", "operator/orgs", {"name": "x"}),
        ("patch", "operator/orgs/b", dict(v, name="x")),
        ("post", "operator/orgs/b/admins", {"account_id": "a"}),
        (
            "patch",
            "operator/orgs/b/quotas",
            dict(v, quota_disk=0, quota_workspaces=0, quota_members=0),
        ),
        ("post", "operator/impersonate/b", None),
        ("delete", "operator/impersonate", None),
    ],
)
def test_foreign(client, method, path, body):
    r = client("a").request(method, path, json=body)
    assert r.status_code in (403, 404), r.text


@pytest.mark.iso
def test_lists(client):
    c = client("a")
    for path, key in [
        ("orgs", "id"),
        ("orgs/current/members", "tenant_id"),
        ("workspaces", "id"),
        ("workspaces/a/members", "tenant_id"),
        ("auth/sessions", "id"),
    ]:
        assert {x[key] for x in c.get(path).json()["items"]} == {"a"}
    for path in ("pending", "invites"):
        assert not c.get(path).json()["items"]
    assert c.get("orgs/current").json()["id"] == "a"
    assert c.get("me").json()["id"] == "a"
    assert c.patch(
        "orgs/current", json=dict(v, name="test", timezone="Europe/Moscow")
    ).is_success
    assert client("b").get("orgs/current").json()["name"] == "b"
    assert c.post("workspaces", json=dict(name="test", type="team")).is_success
    assert client("b").get("workspaces").json()["total"] == 1
    assert c.post("auth/logout").is_success
    assert client("b").get("me").is_success


@pytest.mark.iso
def test_invite(client):
    c = client("a")
    invitation = c.post(
        "invites", json=dict(future, workspace_id="a", ws_role="ws_editor")
    ).json()
    assert client("b").delete("invites/" + invitation["id"], **{}).status_code == 422
    assert (
        client("b").request("DELETE", "invites/" + invitation["id"], json=v).status_code
        == 404
    )
    assert "token_hash" not in c.get("invites").text
    path = "invites/" + invitation["token"] + "/accept"
    p = client("p")
    assert p.post(path).is_success
    assert p.post(path).status_code == 404
    assert p.get("workspaces").json()["total"] == 1
    assert p.get("workspaces/b").status_code == 404
    assert p.post("orgs/switch", json=dict(tenant_id="b")).status_code == 404


@pytest.mark.iso
def test_fk():
    with pytest.raises(IntegrityError), engine.begin() as db:
        db.execute(
            member.insert().values(
                tenant_id="a", workspace_id="b", account_id="u", ws_role="ws_editor"
            )
        )


@pytest.mark.perm
@pytest.mark.parametrize(
    "role,budget,read,write",
    [
        ("ws_manager", False, True, True),
        ("ws_editor", True, True, True),
        ("ws_editor", False, False, False),
        ("ws_commenter", True, False, False),
        ("ws_viewer", True, False, False),
        ("ws_guest", True, False, False),
    ],
)
def test_permissions(role, budget, read, write):
    calc = calculator()
    m = dict(account_id="u", tenant_id="a", org_role="org_member", status="active")
    w = dict(
        id="w",
        type="sandbox",
        tenant_id="a",
        status="active",
        grant=dict(
            account_id="u",
            tenant_id="a",
            workspace_id="w",
            ws_role=role,
            can_edit_budget=budget,
            sections=["goal"],
        ),
    )
    r = calc({"id": "u"}, m, w)
    assert ("budget:read" in r) == read and ("budget:write" in r) == write
    assert ("goal:write" in r) == (role in ("ws_editor", "ws_manager"))
    assert ("issues:write" in r) == (role == "ws_manager")
    assert not calc({"id": "x"}, m, w)
    w["status"] = "archived"
    assert "budget:write" not in calc({"id": "u"}, m, w)


@pytest.mark.perm
def test_manager(client):
    c = client("u")
    assert c.get("workspaces").json()["total"] == 0
    assert c.get("workspaces/a").status_code == 404
    w = c.post("workspaces", json={"type": "project", "name": "План"}).json()
    assert "members:write" in c.get("workspaces/" + w["id"]).json()["permissions"]
    assert (
        client("a")
        .post("workspaces/a/members", json=dict(grant, account_id="u"))
        .is_success
    )
    r = c.get("workspaces/a").json()["permissions"]
    assert "budget:read" in r and "budget:write" not in r and "goal:write" in r
    assert c.post("workspaces/a/archive", json=v).status_code == 403


@pytest.mark.api
def test_operator(client):
    c = client("o")
    assert c.post("orgs/switch", json={"tenant_id": "b"}).is_success
    assert c.post("workspaces/b/archive", json=v).is_success
    assert c.post("operator/impersonate/b").is_success
    assert c.post("workspaces/b/restore", json={"version": 2}).status_code == 403
    assert c.delete("operator/impersonate").is_success
    with engine.connect() as db:
        assert one(db, audit, action="impersonate.stop", tenant_id="b")


@pytest.mark.api
def test_collision(client):
    c = client("a")
    assert c.post("workspaces/a/archive", json=v).is_success
    r = c.post("workspaces/a/restore", json=v)
    assert r.status_code == 409 and r.json()["details"]["current"]["version"] == 2
    assert (
        c.post("workspaces/a/members", json=dict(grant, account_id="u")).status_code
        == 403
    )


@pytest.mark.sec
def test_csrf(client):
    c = client("a")
    c.headers.clear()
    for path, methods in app.openapi()["paths"].items():
        for method in set(methods) & {"post", "delete", "patch", "put"}:
            url = path.removeprefix("/api/v1/").format(
                id="a",
                acc="u",
                token="x",
                plan_id="p",
                item_id="i",
                issue_id="r",
                version_id="v",
                level="environment",
            )
            r = c.request(method, url, json={})
            assert r.status_code == 403 and "CSRF" in r.text, (url, r.text)


@pytest.mark.sec
def test_immutable(client):
    client("a").post("workspaces/a/archive", json=v)
    for q in [audit.update().values(action="changed"), audit.delete()]:
        with pytest.raises(IntegrityError), engine.begin() as db:
            db.execute(q)


@pytest.mark.unit
def test_inactive():
    assert not calculator()(
        {"id": "a"},
        dict(account_id="a", tenant_id="b", status="pending"),
        dict(tenant_id="b"),
    )


@pytest.mark.iso
def test_rename(client):
    assert client("a").patch("workspaces/b", json=dict(v, name="x")).status_code == 404
    c = client("u")
    w = c.post("workspaces", json={"name": "x", "type": "sandbox"}).json()
    path = "workspaces/" + w["id"]
    assert c.patch(path, json=dict(v, name="y")).status_code == 403
    assert client("a").patch(path, json=dict(v, name="y")).is_success
    assert client("o").patch(path, json=dict(version=2, name="z")).is_success


@pytest.mark.perm
def test_grants(client):
    c = client("u")
    wid = c.post("workspaces", json={"name": "x", "type": "sandbox"}).json()["id"]
    for role, code in [("ws_guest", 200), ("ws_manager", 403), ("ws_editor", 403)]:
        assert (
            c.post(
                "invites", json=dict(future, workspace_id=wid, ws_role=role)
            ).status_code
            == code
        )
    assert (
        client("a")
        .patch("orgs/current/members/u", json=dict(v, org_role="org_admin"))
        .status_code
        == 422
    )


@pytest.mark.api
def test_quota(client):
    c = client("o")
    assert c.patch(
        "operator/orgs/a/quotas",
        json=dict(v, quota_workspaces=1, quota_members=2, quota_disk=100),
    ).is_success
    assert (
        client("a").post("workspaces", json={"name": "x", "type": "team"}).status_code
        == 409
    )
    token = client("a").post("invites", json=future).json()["token"]
    assert client("p").post("invites/" + token + "/accept").status_code == 409
    assert c.patch(
        "operator/orgs/a/quotas",
        json=dict(version=2, quota_workspaces=1, quota_members=3, quota_disk=100),
    ).is_success
    assert client("p").post("invites/" + token + "/accept").is_success


@pytest.mark.sec
def test_login(monkeypatch, client):
    from urllib.parse import parse_qs, urlparse

    from fastapi.testclient import TestClient

    from app import auth

    cid = client("o").post("operator/orgs", json={"name": "Цезарь"}).json()["id"]
    c = TestClient(app, base_url="https://test", follow_redirects=False)
    r = c.get("/api/v1/auth/yandex/login?org_id=" + cid)
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    monkeypatch.setattr(
        auth, "identity", lambda code: {"id": "abc", "default_email": "new@test"}
    )
    assert c.get("/auth/yandex/callback?state=wrong&code=x").status_code == 403
    r = c.get("/auth/yandex/callback?state=" + state + "&code=x")
    assert r.status_code == 303
    assert "HttpOnly" in r.headers["set-cookie"] and "Secure" in r.headers["set-cookie"]
    me = c.get("/api/v1/me").json()
    assert me["status"] == "pending" and not me["tenant_id"]
    op = client("o")
    op.post("orgs/switch", json={"tenant_id": cid})
    assert op.get("pending").json()["total"] == 1
    assert op.post(
        "pending/" + me["id"] + "/approve", json=dict(v, org_role="org_member")
    ).is_success
    c.headers["X-CSRF-Token"] = me["csrf_token"]
    assert c.post("/api/v1/orgs/switch", json={"tenant_id": cid}).is_success
    sid = c.get("/api/v1/auth/sessions").json()["items"][0]["id"]
    assert c.delete("/api/v1/auth/sessions/" + sid).is_success
    assert c.get("/api/v1/me").status_code == 401


@pytest.mark.iso
def test_switch_and_revocation(client):
    a, b = client("a"), client("b")
    i = b.post(
        "invites", json=dict(future, workspace_id="b", ws_role="ws_viewer")
    ).json()
    assert a.post("invites/" + i["token"] + "/accept").is_success
    assert a.get("workspaces/a").status_code == 404
    assert a.get("workspaces/b").is_success
    assert a.post("orgs/switch", json={"tenant_id": "a"}).is_success
    assert a.get("workspaces/b").status_code == 404
    assert a.get("workspaces/a").is_success
    assert b.request("DELETE", "orgs/current/members/a", json=v).is_success
    assert a.post("orgs/switch", json={"tenant_id": "b"}).status_code == 404


@pytest.mark.sec
def test_sliding(client):
    from app.access import now
    from app.schema_001 import session

    a = client("a")
    assert a.get("me").is_success
    with engine.begin() as db:
        assert one(db, session, id="a").expires_at > now() + 2591900
        db.execute(
            session.update().where(session.c.id == "a").values(expires_at=now() - 1)
        )
    assert a.get("me").status_code == 401


@pytest.mark.perm
def test_guest(client):
    a, u = client("a"), client("u")
    assert a.post(
        "workspaces/a/members", json={"account_id": "u", "ws_role": "ws_guest"}
    ).is_success
    assert u.get("workspaces/a/members").status_code == 403
    assert a.post("workspaces/a/archive", json=v).is_success
    assert u.get("workspaces/a").status_code == 404
    assert u.get("workspaces").json()["total"] == 0
