import hmac
import os
import re
from contextlib import contextmanager
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select

from .access import Auth, Page, check, digest, now, one, record, token, transaction
from .db import data, engine
from .schema_001 import account, org, session, tenant, uid

router = APIRouter()
AUTHORIZE = "https://oauth.yandex.ru/authorize"


def setting(name):
    v = os.getenv(name)
    check(v, 503, "Не настроен вход через Яндекс")
    return v


@router.get("/auth/yandex/login")
def login(org_id: str = ""):
    state = token()
    args = dict(
        response_type="code",
        client_id=setting("YANDEX_CLIENT_ID"),
        redirect_uri=setting("YANDEX_REDIRECT_URI"),
        state=state,
    )
    check(not org_id or re.fullmatch("[a-f0-9]{32}", org_id), 422)
    res = RedirectResponse(AUTHORIZE + "?" + urlencode(args))
    payload = f"{state}.{org_id}.{now() + 600}"
    res.set_cookie(
        "__Host-oauth",
        payload + "." + digest(payload),
        secure=True,
        httponly=True,
        samesite="lax",
        max_age=600,
    )
    return res


def identity(code):
    try:
        with httpx.Client(timeout=8) as client:
            result = (
                client.post(
                    "https://oauth.yandex.ru/token",
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "client_id": setting("YANDEX_CLIENT_ID"),
                        "client_secret": setting("YANDEX_CLIENT_SECRET"),
                    },
                )
                .raise_for_status()
                .json()
            )
            profile = (
                client.get(
                    "https://login.yandex.ru/info",
                    params={"format": "json"},
                    headers={"Authorization": "OAuth " + result["access_token"]},
                )
                .raise_for_status()
                .json()
            )
            check(profile.get("id") and profile.get("default_email"), 403)
            return profile
    except (httpx.HTTPError, KeyError, ValueError):
        check(False, 503, "Яндекс ID временно недоступен")


def avatar(p, id):
    ref = p.get("default_avatar_id", "")
    if (
        not ref
        or p.get("is_avatar_empty")
        or not re.fullmatch(r"[\w-]+(?:/[\w-]+)?", ref)
    ):
        return
    try:
        raw = (
            httpx.get(
                f"https://avatars.yandex.net/get-yapic/{ref}/islands-200", timeout=4
            )
            .raise_for_status()
            .content
        )
        if not raw.startswith((b"\xff\xd8\xff", b"\x89PNG")):
            return
        path = data / "avatars" / id
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return str(path)
    except (httpx.HTTPError, OSError):
        return


@router.get("/auth/yandex/callback")
def callback(r: Request, state: str, code: str):
    parts = r.cookies.get("__Host-oauth", "").split(".")
    check(
        len(parts) == 4
        and hmac.compare_digest(digest(".".join(parts[:3])).encode(), parts[3].encode())
        and parts[0] == state
        and int(parts[2]) > now()
    )
    tid = parts[1] or None
    p = identity(code)
    sub = str(p["id"])
    check(not sub.startswith("local:"), 403)
    email = p["default_email"].casefold()
    with engine.connect() as conn:
        existing = one(conn, account, yandex_sub=sub)
        check(not one(conn, account, yandex_sub="anon:" + digest(sub)), 403)
    aid = existing.id if existing else uid()
    path = None if existing else avatar(p, aid)
    with contextmanager(transaction)() as db:
        a = one(db, account, yandex_sub=sub)
        if not a:
            op = email == os.getenv(
                "OPERATOR_EMAIL", ""
            ).strip().casefold() and not one(db, account, operator=True)
            db.execute(
                account.insert().values(
                    id=aid,
                    yandex_sub=sub,
                    email=email,
                    display_name=p.get("real_name") or p.get("display_name") or email,
                    avatar_path=path,
                    operator=op,
                    status="active" if op else "pending",
                )
            )
            a = one(db, account, id=aid)
        check(a.status != "anonymized")
        if tid:
            company = one(db, tenant, id=tid)
            check(company, 404)
            m = one(db, org, tenant_id=tid, account_id=a.id)
            if not m and not a.operator and company.status == "active":
                db.execute(
                    org.insert().values(
                        tenant_id=tid, account_id=a.id, status="pending"
                    )
                )
                record(db, tid, a.id, "pending", a.id)
            if not a.operator and (not m or m.status != "active"):
                tid = None
        raw = token()
        db.execute(
            session.insert().values(
                account_id=a.id,
                tenant_id=tid,
                digest=digest(raw),
                csrf_token=token(),
                expires_at=now() + 2592000,
                ip=r.client.host if r.client else None,
                user_agent=r.headers.get("user-agent"),
            )
        )
        record(db, tid, a.id, "login", a.id)
    res = RedirectResponse("/", 303)
    res.delete_cookie("__Host-oauth", secure=True, httponly=True)
    res.set_cookie(
        "__Host-session",
        raw,
        secure=True,
        httponly=True,
        samesite="lax",
        max_age=2592000,
    )
    return res


@router.get("/me")
def me(c=Auth):
    from .harada_acl import clean

    return dict(
        harada_clean=clean(),
        id=c.uid,
        display_name=c.user.display_name,
        email=c.user.email,
        status=c.user.status,
        operator=c.op,
        impersonating=bool(c.s.impersonated),
        tenant_id=c.tid,
        csrf_token=c.s.csrf_token,
        auth_method="password" if c.user.yandex_sub.startswith("local:") else "yandex",
        password_change_required=c.password_change_required,
    )


@router.get("/auth/sessions")
def sessions(c=Auth, page=Page):
    check(not c.s.impersonated)
    s = session.c
    return page(
        c.db,
        select(
            s.id, s.ip, s.user_agent, s.expires_at, (s.id == c.s.id).label("current")
        )
        .where(s.account_id == c.uid, s.revoked_at == None, s.expires_at > now())
        .order_by(s.id),
    )


@router.delete("/auth/sessions/{id}")
def revoke(id: str, c=Auth):
    check(
        c.db.execute(
            session.update()
            .where(session.c.id == id, session.c.account_id == c.uid)
            .values(revoked_at=now())
        ).rowcount,
        404,
    )
    return {"revoked": True}


@router.post("/auth/logout")
def logout(c=Auth):
    revoke(c.s.id, c)
    res = Response(status_code=204)
    res.delete_cookie("__Host-session", secure=True, httponly=True)
    return res
