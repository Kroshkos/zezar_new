import hmac
import os
import secrets
import time
from collections import deque
from contextlib import nullcontext
from threading import Condition

from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy import func, select

from . import harada_acl
from .db import engine
from .rights import calculator
from .schema_001 import account, audit, invite, member, org, session, tenant, ws
from .schema_007 import credential


def now():
    return int(time.time())


def token():
    return secrets.token_urlsafe(32)


def digest(s):
    return hmac.digest(
        os.environ["SESSION_SECRET"].encode(), s.encode(), "sha256"
    ).hex()


def check(ok, status=403, msg=None, details=None):
    if not ok:
        raise HTTPException(
            status,
            {
                "code": str(status),
                "message": msg
                or {
                    401: "Требуется вход",
                    403: "Доступ запрещён",
                    404: "Не найдено",
                    409: "Конфликт",
                    422: "Проверьте данные",
                    503: "Сервис недоступен",
                }.get(status, "Ошибка"),
                "details": details,
            },
        )


def one(db, t, **kw):
    return db.execute(select(t).filter_by(**kw)).mappings().first()


def record(db, tid, actor, action, target, by=None, **meta):
    db.execute(
        audit.insert().values(
            tenant_id=tid,
            actor_id=actor,
            action=action,
            target=target,
            impersonated_by=by,
            at=time.time_ns(),
            meta_json=meta,
        )
    )


class FairWriterLock:
    """FIFO admission between synchronous SQLite writers, including workers.

    The scheduler must not re-acquire ahead of already waiting HTTP mutations.
    A transaction keeps the same BEGIN IMMEDIATE/commit/rollback semantics.
    """

    def __init__(self):
        self.condition = Condition()
        self.waiting = deque()

    def __enter__(self):
        ticket = object()
        with self.condition:
            self.waiting.append(ticket)
            try:
                self.condition.wait_for(lambda: self.waiting[0] is ticket)
            except BaseException:
                self.waiting.remove(ticket)
                self.condition.notify_all()
                raise
        return self

    def __exit__(self, *exc):
        with self.condition:
            self.waiting.popleft()
            self.condition.notify_all()


writer_lock = FairWriterLock()


def transaction():
    with writer_lock if engine.dialect.name == "sqlite" else nullcontext():
        with engine.begin() as db:
            if db.dialect.name == "sqlite":
                db.exec_driver_sql("BEGIN IMMEDIATE")
            yield db


def request_transaction(r: Request):
    # Read transactions acquire no writer lock unless the session needs refresh,
    # an operator requires audit, or an export is being recorded.
    readonly = r.method in ("GET", "HEAD", "OPTIONS") and "/export" not in r.url.path
    if readonly:
        with engine.begin() as db:
            if db.dialect.name == "sqlite":
                db.exec_driver_sql("BEGIN")
            s = one(db, session, digest=digest(r.cookies.get("__Host-session", "")))
            actor = one(db, account, id=s.account_id) if s else None
            readonly = not (
                s and (s.expires_at < now() + 2591940 or (actor and actor.operator))
            )
            if readonly:
                # The session/actor are read from this very snapshot, not from
                # a separate connection or cache. ACL remains request-local.
                r.state.readonly_tx = True
                r.state.auth_snapshot = (s, actor)
                yield db
                return
    r.state.readonly_tx = False
    yield from transaction()


def page(limit: int = Query(50, ge=1), offset: int = Query(0, ge=0)):
    def run(db, q, convert=dict):
        total = db.scalar(select(func.count()).select_from(q.subquery()))
        return {
            "total": total,
            "items": [
                convert(x) for x in db.execute(q.limit(limit).offset(offset)).mappings()
            ],
        }

    return run


class Context:
    def __init__(self, r: Request, db=Depends(request_transaction, scope="function")):
        self.request = r
        self.db = db
        snapshot = getattr(r.state, "auth_snapshot", None)
        s = self.s = (
            snapshot[0]
            if snapshot is not None
            else one(db, session, digest=digest(r.cookies.get("__Host-session", "")))
        )
        check(s and not s.revoked_at and s.expires_at > now(), 401)
        if r.method not in ("GET", "HEAD", "OPTIONS"):
            check(
                hmac.compare_digest(
                    s.csrf_token.encode(), r.headers.get("X-CSRF-Token", "").encode()
                ),
                403,
                "Недействительный CSRF-токен",
            )
            if s.impersonated:
                check(
                    r.method == "DELETE"
                    and r.url.path == "/api/v1/operator/impersonate"
                )
        self.real = (
            snapshot[1] if snapshot is not None else one(db, account, id=s.account_id)
        )
        self.user = one(db, account, id=s.impersonated) if s.impersonated else self.real
        check(
            self.real.status != "anonymized" and self.user.status != "anonymized", 401
        )
        local = self.user.yandex_sub.startswith("local:")
        cred = one(db, credential, id=self.user.id) if local else None
        check(not local or cred, 401)
        self.password_change_required = bool(cred and cred.must_change)
        if self.password_change_required:
            allowed = (r.method, r.url.path) in (
                ("GET", "/api/v1/me"),
                ("POST", "/api/v1/auth/password/change"),
                ("POST", "/api/v1/auth/logout"),
                ("DELETE", "/api/v1/operator/impersonate"),
            )
            check(allowed, 403, "Сначала смените временный пароль")
        self.op = self.real.operator and not s.impersonated
        self.uid = self.user.id
        self.tid = s.tenant_id
        r.state.uid = self.uid
        r.state.tid = self.tid
        self.route = r.scope["route"].path
        self.calc = calculator()
        if harada_acl.clean() and r.method not in ("GET", "HEAD", "OPTIONS"):
            legacy = (
                "/api/v1/workspaces",
                "/api/v1/workspaces/{id}/plans",
                "/api/v1/workspaces/{id}/members",
                "/api/v1/workspaces/{id}/members/{acc}",
                "/api/v1/workspaces/{id}/archive",
                "/api/v1/workspaces/{id}/restore",
                "/api/v1/workspaces/{id}",
                "/api/v1/import",
                "/api/v1/import/{id}/resolve",
                "/api/v1/plans/{plan_id}/copy",
                "/api/v1/plans/{plan_id}/move",
                "/api/v1/operator/impersonate/{id}",
            )
            check(
                r.url.path != "/api/v1/workspaces"
                and self.route not in legacy
                and "/api/v1" + self.route not in legacy,
                403,
                "В новой версии управляйте проектами и ролями через карту",
            )
            check(
                not r.url.path.startswith("/api/v1/invites"),
                403,
                "Назначение через карту",
            )

        if not getattr(r.state, "readonly_tx", False):
            db.execute(
                session.update()
                .where(session.c.id == s.id)
                .values(expires_at=now() + 2592000)
            )
        if self.real.operator:
            self.log(
                "operator.access",
                self.route,
                method=r.method,
                params={k: v for k, v in r.path_params.items() if k != "token"},
            )

    def log(self, action, target, **kw):
        record(
            self.db,
            self.tid,
            self.uid,
            action,
            target,
            self.real.id if self.s.impersonated else None,
            **kw,
        )

    def platform(self):
        check(self.op)

    def scope(self, admin=False):
        check(self.tid, 403, "Выберите организацию")
        self.company = one(self.db, tenant, id=self.tid)
        check(self.company, 404)
        if self.company.status == "archived" and self.request.method not in (
            "GET",
            "HEAD",
            "OPTIONS",
        ):
            check(
                self.route
                in (
                    "/api/v1/notifications/read",
                    "/api/v1/presence",
                    "/api/v1/me/notifications",
                    "/api/v1/me/telegram",
                    "/api/v1/me/telegram/link-token",
                ),
                403,
                "Организация в архиве",
            )
        self.link = (
            self.get(org, account_id=self.uid, status="active")
            if not self.op
            else dict(
                account_id=self.uid,
                tenant_id=self.tid,
                status="active",
                org_role="operator",
            )
        )
        self.role = self.link["org_role"]
        if harada_acl.clean() and not self.op:
            self.role = "org_member"
        if admin:
            check(self.role in ("org_admin", "operator"))
        return self.company

    def query(self, t):
        check(self.tid and t in (org, member, ws, invite, audit))
        return select(t).where(t.c.tenant_id == self.tid).order_by(t.c.id)

    def get(self, t, **kw):
        check(self.tid and t in (org, member, ws, invite, audit))
        row = one(self.db, t, tenant_id=self.tid, **kw)
        check(row, 404)
        return row

    def rights(self, w):
        if harada_acl.clean():
            return harada_acl.access(self.db, self.tid, self.uid, w.id)
        g = one(
            self.db, member, tenant_id=self.tid, workspace_id=w.id, account_id=self.uid
        )
        return self.calc(self.user, self.link, {**w, "grant": g})

    def workspace(self, id, perm="plan:read", write=False):
        self.scope()
        w = self.get(ws, id=id)
        rights = self.rights(w)
        check(rights, 404)
        check(perm in rights and (not write or w.status == "active"))
        return w

    def verify_version(self, row, version, values):
        check(row.tenant_id == self.tid)
        if version != row.version:
            last = self.db.execute(
                select(audit.c.actor_id)
                .where(
                    audit.c.tenant_id == self.tid,
                    audit.c.target == row.id,
                    audit.c.action != "operator.read",
                )
                .order_by(audit.c.at.desc(), audit.c.id.desc())
            ).scalar()
            check(
                False,
                409,
                "Версия изменилась",
                dict(
                    current={k: v for k, v in row.items() if k != "token_hash"},
                    conflicts=list(values),
                    author=last,
                ),
            )

    def update(self, t, row, version, **values):
        self.verify_version(row, version, values)
        res = self.db.execute(
            t.update()
            .where(t.c.tenant_id == self.tid, t.c.id == row.id, t.c.version == version)
            .values(**values, version=version + 1)
        )
        check(res.rowcount == 1, 409)
        self.log(t.name + ".update", row.id, fields=list(values), version=version + 1)
        return dict(row, **values, version=version + 1)

    def quota(self, t):
        limit = self.company.quota_workspaces if t is ws else self.company.quota_members
        q = self.query(t)
        if t is org:
            q = q.where(org.c.status == "active")
        check(
            self.db.scalar(select(func.count()).select_from(q.subquery())) < limit,
            409,
            "Исчерпана квота",
        )


Auth = Depends(Context)
Page = Depends(page)
