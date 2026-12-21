import asyncio
import io
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from PIL import Image
from pypdf import PdfWriter
from starlette.websockets import WebSocketDisconnect
from test_i2 import V, add, create, grant, ok

from app import inbox, live, telegram
from app.access import one
from app.db import engine
from app.schema_001 import audit, tenant
from app.schema_002 import plan
from app.schema_003 import comment, notice


def setup(client, role="ws_editor", **kw):
    c = client("a")
    p = create(c)
    grant(client, role, **kw)
    x = add(c, p)
    return (
        c,
        client("u"),
        p,
        dict(
            target_kind="item",
            target_id=x["id"],
            plan_id=p.split("/")[1],
            body="Проверьте дату",
        ),
    )


def photo(fmt="PNG"):
    f = io.BytesIO()
    Image.new("RGB", (10, 10), "blue").save(f, format=fmt)
    return f.getvalue()


def upload(c, key, data=None):
    return c.post(
        "comments/" + key + "/attachments?filename=test.png",
        content=photo() if data is None else data,
        headers={"Content-Type": "application/octet-stream"},
    )


def post(c, b, **kw):
    return ok(c.post("comments", json={**b, **kw}))


def count(c):
    return ok(c.get("notifications/unread-count"))["count"]


@pytest.mark.api
def test_thread(client):
    c, u, p, b = setup(client)
    n = count(u)
    root = post(c, b, mentions=["u"])
    assert count(u) == n + 1
    reply = post(u, b, parent_comment_id=root["id"])
    assert (
        c.post("comments", json=dict(b, parent_comment_id=reply["id"])).status_code
        == 422
    )
    assert (
        c.post(
            "comments", json=dict(b, parent_comment_id=root["id"], target_field="start")
        ).status_code
        == 404
    )
    path = "comments/" + reply["id"]
    assert c.patch(path, json=dict(V, body="изменение")).status_code == 403
    assert ok(u.patch(path, json=dict(V, body="исправление")))["edited_at"]
    assert u.patch(path, json=dict(V, body="ещё")).status_code == 409
    assert u.request("DELETE", "comments/" + root["id"], json=V).status_code == 403
    assert (
        ok(c.request("DELETE", path, json={"version": 2}))["body"]
        == "Комментарий удалён"
    )
    with engine.connect() as db:
        assert one(db, comment, id=reply["id"]).body == "исправление"
        assert one(db, audit, target=reply["id"], action="comment.delete")


@pytest.mark.perm
def test_guest(client):
    c, u, p, b = setup(client, "ws_guest")
    assert post(u, b)["body"] == b["body"]
    assert u.post("comments", json=dict(b, mentions=["a"])).status_code == 403
    assert c.post("comments", json=dict(b, mentions=["b"])).status_code == 404
    assert (
        c.post(
            "comments", json=dict(b, target_field="cost_fact", mentions=["u"])
        ).status_code
        == 403
    )
    assert u.get("workspaces/a/activity?actor_id=a").status_code == 403
    assert "actor_id" not in u.get("workspaces/a/activity").text
    ok(c.post("workspaces/a/archive", json=V))
    assert u.get("comments?plan_id=" + b["plan_id"]).status_code == 404
    assert c.post("comments", json=b).status_code == 403


@pytest.mark.iso
def test_budget_chain(client):
    c, u, p, b = setup(client, can_edit_budget=True)
    pid = b["plan_id"]
    n = count(u)
    root = post(c, b, target_field="cost_plan", body="9955237", mentions=["u"])
    post(c, b, target_field="cost_plan", parent_comment_id=root["id"], body="9955237")
    f = ok(upload(c, root["id"]))
    assert ok(u.get("comments?plan_id=" + pid))["total"] == 2
    assert count(u) == n + 1
    assert u.get("attachments/" + f["id"]).status_code == 200
    ok(
        c.patch(
            "workspaces/a/members/u",
            json=dict(V, ws_role="ws_editor", can_edit_budget=False),
        )
    )
    prior = live.snapshot("u", pid)[1]
    path = p + "/items/" + b["target_id"]
    ok(c.patch(path, json=dict(V, cost_plan=9955237)))
    assert live.snapshot("u", pid)[1]["cursor"] == prior["cursor"]
    ok(c.patch(path, json=dict(version=2, name="Обновлено", cost_fact=9955237)))
    assert live.snapshot("u", pid)[1]["cursor"] != prior["cursor"]
    assert u.get("attachments/" + f["id"]).status_code == 404
    assert ok(u.get("comments?plan_id=" + pid))["total"] == 0
    assert (
        u.post("comments", json=dict(b, parent_comment_id=root["id"])).status_code
        == 404
    )
    for path in ["workspaces/a/activity", "notifications", "comments?plan_id=" + pid]:
        r = u.get(path)
        assert r.is_success and all(
            k not in r.text
            for k in (
                "9955237",
                "cost_plan",
                "cost_fact",
                "mentioned",
                "comment.create",
            )
        )
    assert "9955237" in c.get("workspaces/a/activity").text
    assert count(u) == n + 1  # change of role replaces the now invisible mention


@pytest.mark.iso
@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "comments?plan_id={pid}"),
        ("post", "comments"),
        ("patch", "comments/{cm}"),
        ("delete", "comments/{cm}"),
        ("post", "comments/{cm}/attachments"),
        ("get", "attachments/{file}"),
        ("delete", "attachments/{file}"),
        ("get", "workspaces/a/activity"),
        ("post", "presence"),
        ("get", "sse?plan_id={pid}"),
        ("post", "notifications/read"),
    ],
)
def test_isolation(client, method, path):
    c, u, p, b = setup(client)
    cm = post(c, b, mentions=["u"])
    file = ok(upload(c, cm["id"]))
    foreign = client("b")
    url = path.format(cm=cm["id"], file=file["id"], pid=b["plan_id"])
    body = {"version": 1}
    if path == "comments":
        body = b
    if method == "patch":
        body["body"] = "z"
    if path == "presence":
        body = {"plan_id": b["plan_id"]}
    if path == "notifications/read":
        body = {"ids": [ok(u.get("notifications"))["items"][0]["id"]]}
    r = foreign.request(method, url, json=body, headers={"Origin": "https://test"})
    assert r.status_code in (403, 404), r.text
    assert not ok(foreign.get("notifications"))["items"]
    assert not count(foreign)


@pytest.mark.api
@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "PDF"])
def test_files(client, fmt):
    c, u, p, b = setup(client)
    key = post(c, b)["id"]
    if fmt == "PDF":
        pdf = PdfWriter()
        pdf.add_blank_page(width=100, height=100)
        f = io.BytesIO()
        pdf.write(f)
        data = f.getvalue()
    else:
        data = photo(fmt)
    row = ok(upload(c, key, data))
    assert row["mime"] == (
        "application/pdf" if fmt == "PDF" else "image/" + fmt.lower()
    )
    url = "attachments/" + row["id"]
    response = u.get(url + "?preview=true")
    assert response.content == data
    assert response.headers["content-disposition"].startswith(
        "attachment" if fmt == "PDF" else "inline"
    )
    assert u.request("DELETE", url, json=V).status_code == 403
    ok(c.request("DELETE", url, json=V))
    assert c.get(url).status_code == 404


@pytest.mark.sec
def test_sniff_limit_quota(client):
    c, u, p, b = setup(client)
    k = post(c, b)["id"]
    for raw in (b"not png", b"%PDF-1.7\nmalformed", photo("GIF"), b"<svg/>"):
        assert upload(c, k, raw).status_code == 415
    assert upload(c, k, b"x" * 10_000_001).status_code == 413
    with engine.begin() as db:
        db.execute(
            tenant.update().where(tenant.c.id == "a").values(quota_disk=len(photo()))
        )
    ok(upload(c, k))
    assert upload(c, k).status_code == 409
    assert upload(u, k).status_code == 403


@pytest.mark.api
def test_notifications(client):
    c, u, p, b = setup(client, sections=["subgoals", "gantt"])
    base = p + "/items/" + b["target_id"]
    ok(c.patch(base + "/assignee", json=dict(V, assignee_id="u")))
    ok(c.patch(base + "/status", json=dict(version=2, status="in_progress")))
    assert u.patch(base, json=dict(V, name="старое")).status_code == 409
    other = add(c, p, slot=1, assignee_id="u")
    ok(
        c.put(
            p + "/items/" + other["id"] + "/deps",
            json=dict(V, depends_on=[b["target_id"]]),
        )
    )
    ok(c.patch(base, json=dict(version=3, end="2026-12-31")))
    ok(c.post("workspaces/a/archive", json=V))
    rows = ok(u.get("notifications"))["items"]
    assert {x["event_type"] for x in rows} >= {
        "assigned",
        "status_changed",
        "edit_conflict",
        "workspace_archived",
        "invite_or_role_changed",
        "dependent_deadline_shifted",
    }
    ok(u.post("notifications/read", json=dict(ids=[x["id"] for x in rows])))
    assert count(u) == 0
    assert (
        c.post("notifications/read", json={"ids": [rows[0]["id"]]}).status_code == 404
    )


@pytest.mark.api
def test_bot(client, monkeypatch):
    c, u, p, b = setup(client)
    monkeypatch.setattr(inbox, "bot_name", "test_bot")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fixture")
    url = ok(u.post("me/telegram/link-token"))["url"]
    key = parse_qs(urlsplit(url).query)["start"][0]
    msg = {
        "text": "/start " + key,
        "chat": {"type": "private", "id": 123},
        "from": {"id": 123, "is_bot": False},
    }
    assert not telegram.bind(dict(msg, chat={"type": "group", "id": 123}))
    assert telegram.bind(msg) and not telegram.bind(msg)
    opts = dict(V, channels={"mentioned": dict(telegram=True, in_app=True)})
    assert ok(u.patch("me/notifications", json=opts))["version"] == 2
    assert u.patch("me/notifications", json=opts).status_code == 409
    post(c, b, mentions=["u"], body="секрет 827716")
    n = count(u)
    wait = {}

    async def failure(method, payload):
        raise httpx.ConnectError("offline")

    async def success(method, payload):
        assert (
            method == "sendMessage"
            and "827716" not in payload["text"]
            and "План" in payload["text"]
        )
        return {"ok": True}

    assert asyncio.run(telegram.deliver(failure, wait))
    assert count(u) == n
    with engine.begin() as db:
        assert one(db, notice, event_type="mentioned").attempts == 1
        db.execute(notice.update().values(due=0))
    assert not asyncio.run(telegram.deliver(success, wait))
    assert asyncio.run(telegram.deliver(success, {}))
    assert count(u) == n
    ok(u.delete("me/telegram"))
    assert not ok(u.get("me/notifications"))["telegram_linked"]


@pytest.mark.iso
def test_ws(client):
    c, u, p, b = setup(client, "ws_guest")
    pid = b["plan_id"]
    url = "wss://test/api/v1/ws?plan_id=" + pid
    valid = {"origin": "https://test"}
    for who, headers in [
        (client("b"), valid),
        (c, {"origin": "https://foreign"}),
        (c, {}),
    ]:
        with (
            pytest.raises(WebSocketDisconnect),
            who.websocket_connect(url, headers=headers),
        ):
            pass
    for who in (u, c):
        ok(who.post("presence", json={"plan_id": pid}))
    with u.websocket_connect(url, headers=valid) as socket:
        state = socket.receive_json()
        assert state["count"] == 2 and "viewers" not in state
        ok(u.delete("auth/sessions/u"))
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()


@pytest.mark.iso
def test_frozen(client):
    c, u, p, b = setup(client)
    cm = post(c, b)
    f = ok(upload(c, cm["id"]))
    with engine.begin() as db:
        db.execute(plan.update().values(status="blocked"))
    for url in [
        "comments?plan_id=" + b["plan_id"],
        "attachments/" + f["id"],
        "workspaces/a/activity?plan_id=" + b["plan_id"],
        "sse?plan_id=" + b["plan_id"],
    ]:
        assert c.get(url, headers={"origin": "https://test"}).status_code == 423
    assert c.post("comments", json=b).status_code == 423
    assert c.post("presence", json={"plan_id": b["plan_id"]}).status_code == 423
    assert not ok(c.get("workspaces/a/activity"))["total"]


@pytest.mark.iso
def test_telegram_recheck(client, monkeypatch):
    c, u, p, b = setup(client, can_edit_budget=True)
    monkeypatch.setattr(inbox, "bot_name", "fixture")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fixture")
    raw = ok(u.post("me/telegram/link-token"))["url"].split("start=")[1]
    assert telegram.bind(
        {
            "text": "/start " + raw,
            "chat": {"type": "private", "id": 432},
            "from": {"id": 432, "is_bot": False},
        }
    )
    ok(
        u.patch(
            "me/notifications",
            json=dict(V, channels={"mentioned": dict(in_app=True, telegram=True)}),
        )
    )
    post(c, b, mentions=["u"], target_field="cost_fact")
    assert telegram.prepare({}) is not None
    ok(c.patch("workspaces/a/members/u", json=dict(V, ws_role="ws_viewer")))
    assert telegram.prepare({}) is None
    with engine.connect() as db:
        assert one(db, notice, event_type="mentioned").channel_state == "cancelled"
    assert "mentioned" not in u.get("notifications").text


@pytest.mark.iso
def test_settings_tenant(client):
    c, u, p, b = setup(client)
    opts = ok(u.get("me/notifications"))
    assert len(opts["channels"]) == 19
    assert all(x["in_app"] and not x["telegram"] for x in opts["channels"].values())
    ok(
        u.patch(
            "me/notifications",
            json=dict(V, channels={"mentioned": dict(in_app=False, telegram=False)}),
        )
    )
    n = count(u)
    post(c, b, mentions=["u"])
    assert count(u) == n
    inv = ok(client("b").post("invites", json={"expires_at": "2099-01-01T00:00:00Z"}))
    ok(u.post("invites/" + inv["token"] + "/accept"))
    assert ok(u.get("me/notifications"))["channels"]["mentioned"]["in_app"]
    assert u.get("comments?plan_id=" + b["plan_id"]).status_code == 404
    assert (
        u.patch(
            "me/notifications", json=dict(V, tenant_id="a", channels={})
        ).status_code
        == 422
    )


@pytest.mark.iso
def test_live_session_switch(client):
    from fastapi import HTTPException

    c, u, p, b = setup(client)
    key, state = live.snapshot("u", b["plan_id"])
    assert (
        u.get(
            "sse?plan_id=" + b["plan_id"], headers={"origin": "https://other"}
        ).status_code
        == 403
    )
    ok(c.request("DELETE", "workspaces/a/members/u", json=V))
    with pytest.raises(HTTPException) as exc:
        live.snapshot("u", b["plan_id"], key)
    assert exc.value.status_code == 404
    assert u.get("comments?plan_id=" + b["plan_id"]).status_code == 404


@pytest.mark.api
def test_attachment_conflict(client):
    c, u, p, b = setup(client)
    key = post(c, b)["id"]
    id = ok(upload(c, key))["id"]
    r = c.request("DELETE", "attachments/" + id, json={"version": 2})
    assert r.status_code == 409 and "path" not in r.text
    ok(c.request("DELETE", "comments/" + key, json=V))
    assert c.get("attachments/" + id).status_code == 404


@pytest.mark.api
def test_filters(client):
    c, u, p, b = setup(client, sections=["gantt"])
    path = p + "/items/" + b["target_id"]
    ok(u.patch(path, json=dict(V, start="2026-10-15")))
    r = ok(
        c.get(
            "workspaces/a/activity?actor_id=u&target_kind=plan_item&target_id="
            + b["target_id"]
        )
    )
    assert r["total"] == 1
    assert r["items"][0]["after_json"] == {"start": "2026-10-15"}
    assert r["items"][0]["before_json"] == {"start": None}
