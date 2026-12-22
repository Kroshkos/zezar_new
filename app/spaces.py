from datetime import date
from typing import Literal

from fastapi import APIRouter
from pydantic import AwareDatetime, Field, model_validator

from . import events
from .access import Auth, Page, check, digest, now, one
from .access import token as random_token
from .assignments import require_unassigned
from .orgs import Body, Change, New, Person, Version, activate, switch_to
from .schema_001 import account, invite, member, org, tenant, uid, ws

router = APIRouter()
WsRole = Literal["ws_manager", "ws_editor", "ws_commenter", "ws_viewer", "ws_guest"]


class Space(New):
    type: Literal["project", "team", "sandbox"]
    ttl_at: date | None = None


class Grant(Body):
    ws_role: WsRole
    can_edit_budget: bool = False
    sections: list[Literal["goal", "subgoals", "structure", "issues", "gantt"]] = Field(
        default_factory=list
    )
    export: bool = False

    @model_validator(mode="after")
    def validate_grant(self):
        if (self.can_edit_budget or self.sections) and self.ws_role != "ws_editor":
            raise ValueError("Только редактор")
        if self.export and self.ws_role not in ("ws_editor", "ws_viewer"):
            raise ValueError("Недопустимый флаг")
        return self


class Join(Grant, Person):
    pass


class Edit(Grant, Version):
    pass


class Invitation(Body):
    org_role: Literal["org_member", "org_manager"] = "org_member"
    workspace_id: str | None = None
    ws_role: WsRole | None = None
    expires_at: AwareDatetime


@router.get("/workspaces")
def spaces(c=Auth, page=Page):
    c.scope()
    q = c.query(ws)
    from .harada_acl import clean

    if clean():
        ids = [r.id for r in c.db.execute(q).mappings() if c.rights(r)]
        return page(
            c.db,
            q.where(ws.c.id.in_(ids)),
            lambda w: dict(w, permissions=sorted(c.rights(w))),
        )
    if c.role not in ("operator", "org_admin"):
        m = member.c
        q = q.join(
            member, (m.workspace_id == ws.c.id) & (m.tenant_id == ws.c.tenant_id)
        ).where(
            m.account_id == c.uid, (ws.c.status == "active") | (m.ws_role != "ws_guest")
        )
    return page(c.db, q, lambda w: dict(w, permissions=sorted(c.rights(w))))


@router.post("/workspaces")
def create(b: Space, c=Auth):
    c.scope()
    check(c.role in ("operator", "org_admin", "org_manager"))
    check(b.type == "sandbox" or not b.ttl_at, 422)
    c.quota(ws)
    id = uid()
    c.db.execute(
        ws.insert().values(
            id=id, tenant_id=c.tid, created_by=c.uid, **b.model_dump(mode="json")
        )
    )
    if not c.op:
        add_grant(c, id, Join(account_id=c.uid, ws_role="ws_manager"))
    c.log("workspace.create", id)
    return c.get(ws, id=id)


@router.get("/workspaces/{id}")
def detail(id: str, c=Auth):
    w = c.workspace(id)
    return dict(w, permissions=sorted(c.rights(w)))


@router.post("/workspaces/{id}/archive")
def archive(id: str, b: Version, c=Auth):
    c.scope(True)
    out = c.update(ws, c.get(ws, id=id), b.version, status="archived")
    events.archived(c, id)
    return out


@router.post("/workspaces/{id}/restore")
def restore(id: str, b: Version, c=Auth):
    c.scope(True)
    return c.update(ws, c.get(ws, id=id), b.version, status="active")


@router.get("/workspaces/{id}/members")
def directory(id: str, c=Auth, page=Page):
    c.workspace(id, "members:read")
    q = (
        c.query(member)
        .join(account, account.c.id == member.c.account_id)
        .where(member.c.workspace_id == id)
    )
    return page(c.db, q.add_columns(account.c.display_name))


def validate_role(w, role):
    check(
        role != "ws_guest" or w.type == "sandbox",
        422,
        "Гости доступны только в песочнице",
    )


def add_grant(c, id, b):
    validate_role(c.get(ws, id=id), b.ws_role)
    c.get(org, account_id=b.account_id, status="active")
    check(
        not one(
            c.db, member, tenant_id=c.tid, account_id=b.account_id, workspace_id=id
        ),
        409,
    )
    c.db.execute(
        member.insert().values(tenant_id=c.tid, workspace_id=id, **b.model_dump())
    )
    events.membership(c, b.account_id, id)
    c.log("workspace.join", id, account=b.account_id, role=b.ws_role)
    return c.get(member, workspace_id=id, account_id=b.account_id)


@router.post("/workspaces/{id}/members")
def join(id: str, b: Join, c=Auth):
    c.workspace(id, "members:write", True)
    return add_grant(c, id, b)


@router.patch("/workspaces/{id}/members/{acc}")
def change(id: str, acc: str, b: Edit, c=Auth):
    w = c.workspace(id, "members:write", True)
    validate_role(w, b.ws_role)
    if b.ws_role == "ws_guest":
        require_unassigned(c, acc, id)
    events.membership(c, acc, id)
    return c.update(
        member,
        c.get(member, workspace_id=id, account_id=acc),
        b.version,
        **b.model_dump(exclude={"version"}),
    )


@router.delete("/workspaces/{id}/members/{acc}")
def leave(id: str, acc: str, b: Version, c=Auth):
    c.workspace(id, "members:write", True)
    m = c.get(member, workspace_id=id, account_id=acc)
    c.verify_version(m, b.version, ["membership"])
    require_unassigned(c, acc, id)
    check(
        c.db.execute(
            member.delete().where(
                member.c.id == m.id,
                member.c.tenant_id == c.tid,
                member.c.version == b.version,
            )
        ).rowcount,
        409,
    )
    c.log("workspace.remove", id, account=acc)
    return {"removed": True}


@router.get("/invites")
def invitations(c=Auth, page=Page):
    c.scope(True)
    return page(
        c.db,
        c.query(invite),
        lambda row: {k: v for k, v in row.items() if k != "token_hash"},
    )


@router.delete("/invites/{id}")
def cancel(id: str, b: Version, c=Auth):
    c.scope(True)
    row = c.get(invite, id=id)
    c.update(invite, row, b.version, revoked_at=now())
    return {"revoked": True}


@router.post("/invites")
def issue(b: Invitation, c=Auth):
    c.scope()
    check(
        bool(b.workspace_id) == bool(b.ws_role) and b.expires_at.timestamp() > now(),
        422,
    )
    if b.workspace_id:
        w = c.workspace(b.workspace_id, "members:write", True)
        validate_role(w, b.ws_role)
        if c.role not in ("operator", "org_admin"):
            check(b.ws_role == "ws_guest" and b.org_role == "org_member")
    else:
        c.scope(True)
    check(b.ws_role != "ws_guest" or b.org_role == "org_member", 422)
    raw = random_token()
    id = uid()
    c.db.execute(
        invite.insert().values(
            tenant_id=c.tid,
            id=id,
            token_hash=digest(raw),
            expires_at=int(b.expires_at.timestamp()),
            **b.model_dump(exclude={"expires_at"}),
        )
    )
    c.log("invite.create", id)
    return dict(id=id, token=raw, version=1)


@router.post("/invites/{token}/accept")
def accept(token: str, c=Auth):
    check(not c.op)
    i = one(c.db, invite, token_hash=digest(token))
    check(i and not i.used_at and not i.revoked_at and i.expires_at > now(), 404)
    c.tid = i.tenant_id
    c.company = one(c.db, tenant, id=c.tid)
    check(c.company.status == "active", 403, "Организация в архиве")
    if i.workspace_id:
        check(c.get(ws, id=i.workspace_id).status == "active")
    m = one(c.db, org, tenant_id=c.tid, account_id=c.uid)
    if not m or m.status != "active":
        activate(c, c.uid, i.org_role)
    if i.workspace_id:
        add_grant(c, i.workspace_id, Join(account_id=c.uid, ws_role=i.ws_role))
    c.update(invite, i, i.version, used_by=c.uid, used_at=now())
    return switch_to(c, c.tid)


@router.patch("/workspaces/{id}")
def rename(id: str, b: Change, c=Auth):
    c.scope(True)
    w = c.workspace(id, write=True)
    return c.update(ws, w, b.version, name=b.name)
