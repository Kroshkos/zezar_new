"""D36. REST heartbeats, read-only WS/SSE. No request transaction held across a yield."""

import asyncio
import json
import os
import time
from threading import Lock
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from .access import Auth, check, digest, now, one, record
from .db import engine
from .events import rights
from .orgs import Body, Name
from .plans import Plan
from .rights import calculator
from .schema_001 import account, member, org, session, ws
from .schema_003 import activity
from .schema_005 import plan
from .schema_007 import credential

router = APIRouter(tags=["И3 · Live"])
viewers = {}
lock = Lock()


class Ping(Body):
    plan_id: Name


@router.post("/presence")
def presence(b: Ping, c=Auth):
    p = Plan(b.plan_id, c)
    with lock:
        viewers[c.s.id] = (c.tid, p.p.id, c.uid, time.monotonic() + 35)
    return {"ok": True}


def origin(conn, websocket):
    public = urlsplit(os.getenv("YANDEX_REDIRECT_URI", ""))
    check(public.scheme == "https" and public.netloc, 503)
    expected = "https://" + public.netloc
    supplied = conn.headers.get("origin")
    check(
        supplied == expected
        or (
            not websocket
            and supplied is None
            and conn.headers.get("sec-fetch-site") == "same-origin"
        ),
        403,
    )


def snapshot(raw, pid, initial=None):
    with engine.begin() as db:
        s = one(db, session, digest=digest(raw))
        check(s and not s.revoked_at and s.expires_at > now() and s.tenant_id, 401)
        actor = s.impersonated or s.account_id
        cred = one(db, credential, id=actor)
        check(not cred or not cred.must_change, 403)
        p = one(db, plan, tenant_id=s.tenant_id, id=pid)
        check(p, 404)
        perms = rights(db, s.tenant_id, actor, p.workspace_id)
        check("plan:read" in perms, 404)
        check(p.status != "blocked", 423, "План заблокирован")
        identity = (s.id, s.tenant_id, actor, perms)
        if initial is not None:
            check(identity == initial)
        elif one(db, account, id=s.account_id).operator:
            record(
                db,
                s.tenant_id,
                actor,
                "operator.live",
                pid,
                s.account_id if s.impersonated else None,
            )
        with lock:
            for sid, entry in list(viewers.items()):
                if entry[3] <= time.monotonic():
                    viewers.pop(sid, None)
            online = {
                sid: e[2] for sid, e in viewers.items() if e[:2] == (s.tenant_id, pid)
            }
        users = set()
        if online:
            for sess in db.execute(
                select(session).where(
                    session.c.id.in_(online),
                    session.c.tenant_id == s.tenant_id,
                    session.c.revoked_at.is_(None),
                    session.c.expires_at > now(),
                )
            ).mappings():
                if online[sess.id] == (sess.impersonated or sess.account_id):
                    users.add(online[sess.id])
        names = {}
        if users:
            # Revalidate all viewing accounts in a bounded number of queries.
            w = one(db, ws, tenant_id=s.tenant_id, id=p.workspace_id)
            calc = calculator()
            links = {
                m.account_id: m
                for m in db.execute(
                    select(org).where(
                        org.c.tenant_id == s.tenant_id,
                        org.c.account_id.in_(users),
                        org.c.status == "active",
                    )
                ).mappings()
            }
            grants = {
                m.account_id: m
                for m in db.execute(
                    select(member).where(
                        member.c.tenant_id == s.tenant_id,
                        member.c.workspace_id == w.id,
                        member.c.account_id.in_(users),
                    )
                ).mappings()
            }
            for a in db.execute(
                select(account).where(
                    account.c.id.in_(users), account.c.status == "active"
                )
            ).mappings():
                if a.operator or (
                    a.id in links
                    and calc(a, links[a.id], {**w, "grant": grants.get(a.id)})
                ):
                    names[a.id] = a.display_name
        a = activity.c
        q = select(a.id, a.action).where(a.tenant_id == s.tenant_id, a.plan_id == pid)
        if "budget:read" not in perms:
            q = q.where(a.restricted.is_(False))
        latest = db.execute(q.order_by(a.created.desc()).limit(1)).first()
        data = dict(
            count=len(names),
            cursor=latest.id if latest else None,
            action=latest.action if latest else None,
        )
        if "members:read" in perms:
            data["viewers"] = sorted(names.values())
        return identity, data


@router.websocket("/ws")
async def websocket(ws: WebSocket, plan_id: str):
    raw = ws.cookies.get("__Host-session", "")
    try:
        origin(ws, True)
        key, state = await asyncio.to_thread(snapshot, raw, plan_id)
        await ws.accept()
        while True:
            await ws.send_json(state)
            try:
                msg = await asyncio.wait_for(ws.receive(), 0.5)
                if msg["type"] == "websocket.disconnect":
                    return
                await ws.close(code=1008)
                return
            except asyncio.TimeoutError:
                pass
            _, state = await asyncio.to_thread(snapshot, raw, plan_id, key)
    except HTTPException as e:
        await ws.close(code=4000 + e.status_code)
    except WebSocketDisconnect:
        return


@router.get(
    "/sse",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def sse(request: Request, plan_id: str):
    origin(request, False)
    raw = request.cookies.get("__Host-session", "")
    key, initial = await asyncio.to_thread(snapshot, raw, plan_id)

    async def stream():
        data = initial
        while True:
            yield "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"
            await asyncio.sleep(0.5)
            try:
                _, data = await asyncio.to_thread(snapshot, raw, plan_id, key)
            except HTTPException:
                yield "event: revoked\ndata: {}\n\n"
                return

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )
