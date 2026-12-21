"""Operator-managed local accounts: no public registration or email merging."""

import hmac
import time
from collections import OrderedDict
from contextlib import contextmanager
from threading import Lock
from typing import Annotated, Literal

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import or_, select

from .access import Auth, Page, check, digest, now, one, record, token, transaction
from .db import engine
from .orgs import activate, platform_org
from .schema_001 import account, org, session, uid
from .schema_007 import credential

router = APIRouter(tags=["Локальные аккаунты"])
hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
dummy = hasher.hash(token())
attempts = OrderedDict()
attempt_lock = Lock()
Password = Annotated[str, Field(min_length=12, max_length=128)]
InputPassword = Annotated[str, Field(min_length=1, max_length=128)]
Login = Annotated[str, Field(min_length=1, max_length=128)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Create(Body):
    tenant_id: str
    org_role: Literal["org_admin", "org_manager", "org_member"]
    login: Login
    display_name: Annotated[str, Field(min_length=1, max_length=200)]
    password: Password


class LoginBody(Body):
    login: Login
    password: InputPassword


class Reset(Body):
    version: PositiveInt
    password: Password


class Change(Body):
    current_password: InputPassword
    new_password: Password


def normalized(raw):
    value = raw.strip().casefold()
    check(
        value
        and len(value) <= 128
        and not any(x.isspace() or not x.isprintable() for x in value),
        422,
        "Некорректный логин",
    )
    return value


def limit(*keys):
    """Bound storage and attempts in the single application process."""
    at = time.monotonic()
    with attempt_lock:
        while attempts and next(iter(attempts.values()))[0] <= at:
            attempts.popitem(last=False)
        for key, maximum in keys:
            expiry, count = attempts.get(key, (at + 900, 0))
            check(count < maximum, 429, "Слишком много попыток. Повторите позже.")
        for key, _ in keys:
            if key not in attempts:
                check(
                    len(attempts) < 20000,
                    429,
                    "Слишком много попыток. Повторите позже.",
                )
            expiry, count = attempts.get(key, (at + 900, 0))
            attempts[key] = (expiry, count + 1)


def verify(encoded, raw):
    try:
        return hasher.verify(encoded, raw)
    except VerificationError:
        return False


def revoke_all(db, aid):
    db.execute(
        session.update()
        .where(
            or_(session.c.account_id == aid, session.c.impersonated == aid),
            session.c.revoked_at.is_(None),
        )
        .values(revoked_at=now())
    )


def issue(db, r, aid, forced):
    tenants = (
        []
        if forced
        else list(
            db.scalars(
                select(org.c.tenant_id).where(
                    org.c.account_id == aid, org.c.status == "active"
                )
            )
        )
    )
    tid = tenants[0] if len(tenants) == 1 else None
    raw = token()
    db.execute(
        session.insert().values(
            account_id=aid,
            tenant_id=tid,
            digest=digest(raw),
            csrf_token=token(),
            expires_at=now() + 2592000,
            ip=r.client.host if r.client else None,
            user_agent=r.headers.get("user-agent"),
        )
    )
    res = JSONResponse({"password_change_required": forced})
    res.set_cookie(
        "__Host-session",
        raw,
        secure=True,
        httponly=True,
        samesite="lax",
        max_age=2592000,
    )
    return res


@router.get("/auth/password/csrf")
def prelogin():
    raw = token()
    payload = f"{raw}.{now() + 600}"
    res = JSONResponse({"csrf_token": raw})
    res.set_cookie(
        "__Host-login-csrf",
        payload + "." + digest(payload),
        secure=True,
        httponly=True,
        samesite="lax",
        max_age=600,
    )
    return res


def login_csrf(r: Request):
    parts = r.cookies.get("__Host-login-csrf", "").split(".")
    check(
        len(parts) == 3
        and len(parts[1]) <= 12
        and parts[1].isascii()
        and parts[1].isdigit()
        and hmac.compare_digest(digest(".".join(parts[:2])).encode(), parts[2].encode())
        and int(parts[1]) > now()
        and hmac.compare_digest(
            parts[0].encode(), r.headers.get("X-CSRF-Token", "").encode()
        ),
        403,
        "Недействительный CSRF-токен",
    )


@router.post("/auth/password/login", dependencies=[Depends(login_csrf)])
def login(b: LoginBody, r: Request):
    name = normalized(b.login)
    ip = r.client.host if r.client else ""
    limit((("login", digest(name)), 5), (("ip", ip), 60))
    with engine.connect() as db:
        cred = one(db, credential, login=name)
    valid = verify(cred.password_hash if cred else dummy, b.password)
    check(cred and valid, 401, "Неверный логин или пароль")
    with contextmanager(transaction)() as db:
        fresh = one(db, credential, id=cred.id)
        a = one(db, account, id=cred.id)
        check(
            fresh and fresh.version == cred.version and a and a.status == "active",
            401,
            "Неверный логин или пароль",
        )
        db.execute(
            session.update()
            .where(session.c.digest == digest(r.cookies.get("__Host-session", "")))
            .values(revoked_at=now())
        )
        res = issue(db, r, a.id, fresh.must_change)
        record(db, None, a.id, "login.password", a.id)
    res.delete_cookie("__Host-login-csrf", secure=True, httponly=True)
    return res


@router.post("/auth/password/change")
def change(b: Change, r: Request, c=Auth):
    check(not c.s.impersonated)
    cred = one(c.db, credential, id=c.uid)
    check(cred, 403, "Доступно только для входа по паролю")
    limit(
        (("change", c.uid), 5),
    )
    check(
        verify(cred.password_hash, b.current_password), 403, "Неверный текущий пароль"
    )
    check(
        b.new_password != b.current_password,
        422,
        "Новый пароль должен отличаться от текущего",
    )
    c.db.execute(
        credential.update()
        .where(credential.c.id == c.uid)
        .values(
            password_hash=hasher.hash(b.new_password),
            must_change=False,
            version=cred.version + 1,
        )
    )
    revoke_all(c.db, c.uid)
    c.log("password.change", c.uid)
    return issue(c.db, r, c.uid, False)


@router.get("/operator/local-accounts")
def list_accounts(q: str = "", c=Auth, page=Page):
    c.platform()
    t = credential.c
    a = account.c
    return page(
        c.db,
        select(t.id, t.login, t.version, t.must_change, a.display_name)
        .join(account, a.id == t.id)
        .where(
            a.status == "active",
            t.login.contains(q.strip().casefold(), autoescape=True),
        )
        .order_by(t.login),
    )


@router.post("/operator/local-accounts", status_code=201)
def create(b: Create, c=Auth):
    platform_org(c, b.tenant_id)
    name = normalized(b.login)
    display = b.display_name.strip()
    check(display, 422, "Укажите имя")
    check(not one(c.db, credential, login=name), 409, "Логин занят")
    aid = uid()
    c.db.execute(
        account.insert().values(
            id=aid,
            yandex_sub="local:" + aid,
            email="",
            display_name=display,
            status="active",
            operator=False,
        )
    )
    c.db.execute(
        credential.insert().values(
            id=aid, login=name, password_hash=hasher.hash(b.password)
        )
    )
    activate(c, aid, b.org_role)
    c.log("password.account.create", aid)
    return {"id": aid, "login": name, "version": 1, "must_change": True}


@router.post("/operator/local-accounts/{id}/reset-password")
def reset(id: str, b: Reset, c=Auth):
    c.platform()
    cred = one(c.db, credential, id=id)
    check(cred, 404)
    check(cred.version == b.version, 409, "Учётные данные изменились")
    check(
        not verify(cred.password_hash, b.password),
        422,
        "Временный пароль должен отличаться от текущего",
    )
    c.db.execute(
        credential.update()
        .where(credential.c.id == id)
        .values(
            password_hash=hasher.hash(b.password),
            must_change=True,
            version=cred.version + 1,
        )
    )
    revoke_all(c.db, id)
    record(c.db, None, c.uid, "password.reset", id)
    return {"id": id, "version": cred.version + 1, "must_change": True}
