"""§6.1 D31–D33. Replies inherit the exact field and its visibility."""

from time import time_ns
from typing import Literal

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import select

from .access import Auth, Page, check, now, one
from .domain import COST, DATES
from .events import journal, rights, send
from .orgs import Body, Name, Version
from .plans import Plan
from .schema_001 import account, member, uid
from .schema_003 import attachment, comment, mention
from .schema_005 import issue
from .schema_010 import item

router = APIRouter(tags=["И3 · Обсуждения"])
FIELDS = {
    "plan": {"name", "goal"},
    "item": {"name", "status", "assignee_id", "milestone_type", "depends_on", "reason"}
    | COST
    | DATES,
    "issue": {"name", "owner_id", "severity", "status"},
}


class Text(Body):
    body: Name
    mentions: list[Name] = Field(default_factory=list)


class Post(Text):
    plan_id: Name
    target_kind: Literal["plan", "item", "issue"]
    target_id: Name
    target_field: Name | None = None
    parent_comment_id: Name | None = None


class Edit(Text, Version):
    pass


def target(p, kind, key, field):
    check(kind in FIELDS and (not field or field in FIELDS[kind]), 422)
    if field in COST:
        check(p.money)
    if kind == "plan":
        check(p.p.id == key, 404)
    else:
        p.get(item if kind == "item" else issue, key)


def load(c, key, write=False, deleted=False):
    c.scope()
    r = one(c.db, comment, tenant_id=c.tid, id=key)
    check(r, 404)
    p = Plan(r.plan_id, c)
    check(r.workspace_id == p.w.id and (not r.restricted or p.money), 404)
    target(p, r.target_kind, r.target_id, r.target_field)
    if write:
        check("comment" in p.rights and p.p.status == "active")
    check(deleted or not r.deleted_at, 404)
    return p, r


def authors(p, r):
    return r.author_id == p.c.uid


def moderator(p):
    return "members:write" in p.rights


def file_info(f):
    return {k: f[k] for k in ("id", "filename", "mime", "size", "version")}


def mention_ids(p, key):
    return set(
        p.db.scalars(
            select(mention.c.account_id).where(
                mention.c.tenant_id == p.c.tid,
                mention.c.comment_id == key,
                mention.c.ended.is_(None),
            )
        )
    )


def present(p, r):
    out = {
        k: r[k]
        for k in (
            "id",
            "version",
            "created",
            "edited_at",
            "deleted_at",
            "target_id",
            "target_kind",
            "target_field",
            "parent_comment_id",
        )
    }
    if r.deleted_at:
        return dict(out, body="Комментарий удалён", attachments=[], mentions=[])
    writable = (
        "comment" in p.rights and p.p.status == "active" and not p.c.s.impersonated
    )
    files = p.db.execute(
        select(attachment).filter_by(
            tenant_id=p.c.tid, comment_id=r.id, deleted_at=None
        )
    ).mappings()
    return dict(
        out,
        author=one(p.db, account, id=r.author_id).display_name,
        body=r.body,
        can_edit=writable and authors(p, r),
        can_delete=writable and (authors(p, r) or moderator(p)),
        attachments=[file_info(f) for f in files],
        mentions=sorted(mention_ids(p, r.id)) if "members:read" in p.rights else [],
    )


def notify(p, r, ids):
    c = p.c
    check(not ids or "members:read" in p.rights)
    old = mention_ids(p, r.id)
    ids = set(ids)
    for aid in ids:
        c.get(member, workspace_id=p.w.id, account_id=aid)
        if r.restricted:
            check(
                "budget:read" in rights(p.db, c.tid, aid, p.w.id),
                403,
                "У адресата нет доступа к обсуждению",
            )
    for aid in ids - old:
        p.db.execute(
            mention.insert().values(
                tenant_id=c.tid, comment_id=r.id, account_id=aid, created=time_ns()
            )
        )
        send(p.db, c.tid, aid, "mentioned", p.w.id, p.p.id, r.restricted)
    if old - ids:
        p.db.execute(
            mention.update()
            .where(
                mention.c.tenant_id == c.tid,
                mention.c.comment_id == r.id,
                mention.c.ended.is_(None),
                mention.c.account_id.in_(old - ids),
            )
            .values(ended=now())
        )


def event(p, r, action):
    journal(p.c, p.w.id, p.p.id, action, "comment", r.id, restricted=r.restricted)
    p.c.log(action, r.id, plan_id=p.p.id)


@router.get("/comments")
def comments(
    plan_id: str,
    target_kind: str | None = None,
    target_id: str | None = None,
    target_field: str | None = None,
    c=Auth,
    page=Page,
):
    p = Plan(plan_id, c)
    q = select(comment).filter_by(tenant_id=c.tid, workspace_id=p.w.id, plan_id=plan_id)
    if target_kind or target_id:
        check(target_kind and target_id, 422)
        target(p, target_kind, target_id, target_field)
        q = q.filter_by(target_kind=target_kind, target_id=target_id)
    else:
        q = q.where(
            (comment.c.target_kind == "plan")
            | (
                (comment.c.target_kind == "item")
                & comment.c.target_id.in_(p.query(item).with_only_columns(item.c.id))
            )
            | (
                (comment.c.target_kind == "issue")
                & comment.c.target_id.in_(p.query(issue).with_only_columns(issue.c.id))
            )
        )
    if target_field:
        q = q.filter_by(target_field=target_field)
    if not p.money:
        q = q.where(comment.c.restricted.is_(False))
    return page(c.db, q.order_by(comment.c.created), lambda row: present(p, row))


@router.post("/comments")
def post(b: Post, c=Auth):
    p = Plan(b.plan_id, c)
    check("comment" in p.rights and p.p.status == "active")
    target(p, b.target_kind, b.target_id, b.target_field)
    if b.parent_comment_id:
        _, root = load(c, b.parent_comment_id)
        check(
            (root.plan_id, root.target_kind, root.target_id, root.target_field)
            == (b.plan_id, b.target_kind, b.target_id, b.target_field),
            404,
        )
        check(not root.parent_comment_id, 422, "Доступен один уровень ответов")
    key = uid()
    c.db.execute(
        comment.insert().values(
            id=key,
            tenant_id=c.tid,
            workspace_id=p.w.id,
            author_id=c.uid,
            restricted=b.target_field in COST,
            created=time_ns(),
            **b.model_dump(exclude={"mentions"}),
        )
    )
    r = one(c.db, comment, tenant_id=c.tid, id=key)
    notify(p, r, b.mentions)
    event(p, r, "comment.create")
    return present(p, r)


def verify(p, r, version):
    if r.version != version:
        p.c.request.state.conflict = (p.c.tid, p.c.uid, p.w.id, p.p.id, r.restricted)
        check(
            False,
            409,
            "Ваша версия устарела",
            dict(
                current=present(p, r),
                conflicts=["body", "mentions"],
                author=one(p.db, account, id=r.author_id).display_name,
            ),
        )


@router.patch("/comments/{id}")
def edit(id: str, b: Edit, c=Auth):
    p, r = load(c, id, True)
    check(authors(p, r))
    verify(p, r, b.version)
    notify(p, r, b.mentions)
    c.update(comment, r, b.version, body=b.body, edited_at=now())
    event(p, r, "comment.edit")
    return present(p, one(c.db, comment, id=id, tenant_id=c.tid))


@router.delete("/comments/{id}")
def delete(id: str, b: Version, c=Auth):
    p, r = load(c, id, True)
    check(authors(p, r) or moderator(p))
    verify(p, r, b.version)
    c.update(comment, r, b.version, deleted_at=now(), deleted_by=c.uid)
    event(p, r, "comment.delete")
    return present(p, one(c.db, comment, id=id, tenant_id=c.tid))
