from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt
from sqlalchemy import select

from . import events
from .access import Auth, Page, check, now, one, record
from .assignments import require_unassigned
from .schema_001 import account, member, org, session, tenant, uid
from .schema_007 import credential

router = APIRouter()
Name = Annotated[str, Field(min_length=1)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Version(Body):
    version: PositiveInt


class New(Body):
    name: Name


class Change(New, Version):
    pass


class OperatorChange(Version):
    name: Name | None = None
    status: Literal["archived"] | None = None


class Switch(Body):
    tenant_id: Name


class Person(Body):
    account_id: Name


class Quotas(Version):
    quota_workspaces: NonNegativeInt
    quota_members: NonNegativeInt
    quota_disk: NonNegativeInt


class EditOrg(Change):
    timezone: Name


class Role(Version):
    org_role: Literal["org_member", "org_manager"]


def switch_to(c, tid):
    c.db.execute(session.update().where(session.c.id == c.s.id).values(tenant_id=tid))
    c.tid = tid
    c.log("switch", tid)
    return {"tenant_id": tid}


@router.get("/orgs")
def mine(c=Auth, page=Page):
    return page(
        c.db,
        select(tenant, org.c.org_role)
        .join(org, org.c.tenant_id == tenant.c.id)
        .where(org.c.account_id == c.uid, org.c.status == "active")
        .order_by(tenant.c.id),
    )


@router.post("/orgs/switch")
def switch(b: Switch, c=Auth):
    check(
        one(c.db, tenant, id=b.tenant_id)
        if c.op
        else one(c.db, org, tenant_id=b.tenant_id, account_id=c.uid, status="active"),
        404,
    )
    return switch_to(c, b.tenant_id)


@router.get("/orgs/current")
def current(c=Auth):
    return dict(c.scope(), org_role=c.role)


@router.patch("/orgs/current")
def edit(b: EditOrg, c=Auth):
    t = c.scope(True)
    try:
        ZoneInfo(b.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        check(False, 422, "Неизвестный часовой пояс")
    return c.update(tenant, t, b.version, name=b.name, timezone=b.timezone)


@router.get("/operator/orgs")
def companies(c=Auth, page=Page):
    c.platform()

    def logged(row):
        record(c.db, row.id, c.uid, "operator.read", row.id)
        return dict(row)

    return page(c.db, select(tenant).order_by(tenant.c.id), logged)


@router.post("/operator/orgs")
def create(b: New, c=Auth):
    c.platform()
    id = uid()
    c.db.execute(tenant.insert().values(id=id, tenant_id=id, name=b.name))
    record(c.db, id, c.uid, "tenant.create", id)
    return one(c.db, tenant, id=id)


def platform_org(c, id):
    c.platform()
    c.tid = id
    c.scope()


@router.patch("/operator/orgs/{id}")
def rename(id: str, b: OperatorChange, c=Auth):
    platform_org(c, id)
    c.verify_version(c.company, b.version, ["name", "status"])
    values = b.model_dump(exclude_none=True, exclude={"version"})
    check(values, 422)
    if b.status == "archived":
        import json

        from .db import data
        from .exports import docs
        from .schema_001 import ws

        archive = {
            "schema_version": 2,
            "plans": [
                d for w in c.db.execute(c.query(ws)).mappings() for d in docs(c, w)
            ],
        }
        folder = data / "offboarding" / id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (uid() + ".json")
        path.write_text(json.dumps(archive, ensure_ascii=False), encoding="utf-8")
        c.db.execute(
            ws.update()
            .where(ws.c.tenant_id == id)
            .values(status="archived", version=ws.c.version + 1)
        )
        c.log("tenant.archive", id, export_id=path.stem)
    return c.update(tenant, c.company, b.version, **values)


@router.patch("/operator/orgs/{id}/quotas")
def quota(id: str, b: Quotas, c=Auth):
    platform_org(c, id)
    return c.update(tenant, c.company, b.version, **b.model_dump(exclude={"version"}))


@router.get("/operator/accounts")
def accounts(q: str, c=Auth, page=Page):
    c.platform()
    a = account.c
    return page(
        c.db,
        select(a.id, a.display_name, a.email, a.status)
        .where(a.email.contains(q, autoescape=True))
        .order_by(a.id),
    )


def activate(c, aid, role):
    from .harada_acl import clean

    if clean():
        role = "org_member"
    check(c.company.status == "active", 403, "Организация в архиве")
    a = one(c.db, account, id=aid)
    check(a and a.status != "anonymized" and not a.operator, 404)
    m = one(c.db, org, tenant_id=c.tid, account_id=aid)
    if not m or m.status != "active":
        c.quota(org)
    values = dict(org_role=role, approved_by=c.uid, approved_at=now(), status="active")
    if m:
        c.update(org, m, m.version, **values)
    else:
        c.db.execute(org.insert().values(tenant_id=c.tid, account_id=aid, **values))
    c.db.execute(account.update().where(account.c.id == aid).values(status="active"))
    events.membership(c, aid)
    c.log("membership.activate", aid, role=role)
    return c.get(org, account_id=aid)


@router.post("/operator/orgs/{id}/admins")
def admin(id: str, b: Person, c=Auth):
    platform_org(c, id)
    return activate(c, b.account_id, "org_admin")


@router.post("/operator/impersonate/{id}")
def start(id: str, c=Auth):
    c.platform()
    check(one(c.db, org, tenant_id=c.tid, account_id=id, status="active"), 404)
    cred = one(c.db, credential, id=id)
    check(
        not cred or not cred.must_change,
        403,
        "Пользователь должен сменить временный пароль",
    )
    c.db.execute(session.update().where(session.c.id == c.s.id).values(impersonated=id))
    c.log("impersonate.start", id)
    return {"id": id}


@router.delete("/operator/impersonate")
def stop(c=Auth):
    check(c.real.operator and c.s.impersonated)
    c.log("impersonate.stop", c.uid)
    c.db.execute(
        session.update().where(session.c.id == c.s.id).values(impersonated=None)
    )
    return {"stopped": True}


def directory(c, page, status):
    c.scope(True)
    return page(
        c.db,
        c.query(org)
        .join(account, account.c.id == org.c.account_id)
        .add_columns(account.c.display_name, account.c.email)
        .where(org.c.status == status),
    )


@router.get("/pending")
def pending(c=Auth, page=Page):
    return directory(c, page, "pending")


@router.get("/orgs/current/members")
def members(c=Auth, page=Page):
    return directory(c, page, "active")


@router.post("/pending/{id}/approve")
def approve(id: str, b: Role, c=Auth):
    c.scope(True)
    m = c.get(org, account_id=id, status="pending")
    c.verify_version(m, b.version, ["status", "org_role"])
    return activate(c, id, b.org_role)


@router.post("/pending/{id}/reject")
def reject(id: str, b: Version, c=Auth):
    c.scope(True)
    return c.update(
        org, c.get(org, account_id=id, status="pending"), b.version, status="rejected"
    )


@router.patch("/orgs/current/members/{id}")
def role(id: str, b: Role, c=Auth):
    c.scope(True)
    m = c.get(org, account_id=id, status="active")
    check(c.op or m.org_role != "org_admin")
    events.membership(c, id)
    return c.update(org, m, b.version, org_role=b.org_role)


@router.delete("/orgs/current/members/{id}")
def remove(id: str, b: Version, c=Auth):
    c.scope(True)
    m = c.get(org, account_id=id, status="active")
    check(c.op or m.org_role != "org_admin")
    require_unassigned(c, id)
    out = c.update(org, m, b.version, status="removed")
    from .harada_acl import clean

    if clean():
        from .access import now
        from .schema_008 import grant

        c.db.execute(
            grant.update()
            .where(
                grant.c.tenant_id == c.tid,
                grant.c.account_id == id,
                grant.c.revoked_at.is_(None),
            )
            .values(revoked_at=now(), version=grant.c.version + 1)
        )
    c.db.execute(
        member.delete().where(member.c.tenant_id == c.tid, member.c.account_id == id)
    )
    c.db.execute(
        session.update()
        .where(session.c.tenant_id == c.tid, session.c.account_id == id)
        .values(tenant_id=None)
    )
    return out
