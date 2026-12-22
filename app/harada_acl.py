"""Single project ACL for the clean edition. Legacy membership is a projection, never authority."""

import os

from sqlalchemy import select

from .rights import MANAGE, READ
from .schema_001 import account, org, ws
from .schema_005 import plan
from .schema_008 import binding, grant, node


def clean():
    return os.getenv("CAESAR_HARADA_ONLY", "true").lower() == "true"


def find(db, table, **kw):
    return db.execute(select(table).filter_by(**kw)).mappings().first()


def lineage(db, tid, pid):
    ids = []
    while pid and pid not in ids:
        n = find(db, node, tenant_id=tid, id=pid, deleted_at=None)
        if not n:
            return []
        ids.append(pid)
        pid = n.parent_id
    return ids


def project_for_workspace(db, tid, wid):
    return (
        db.execute(
            select(binding)
            .join(
                plan,
                (binding.c.tenant_id == plan.c.tenant_id)
                & (binding.c.plan_id == plan.c.id),
            )
            .where(binding.c.tenant_id == tid, plan.c.workspace_id == wid)
        )
        .mappings()
        .first()
    )


def role_for(db, tid, aid, pid):
    a = find(db, account, id=aid, status="active")
    if not a:
        return None, set()
    path = lineage(db, tid, pid)
    if not path:
        return None, set()
    if a.operator:
        return "operator", set()
    if not find(db, org, tenant_id=tid, account_id=aid, status="active"):
        return None, set()
    gs = (
        db.execute(
            select(grant).where(
                grant.c.tenant_id == tid,
                grant.c.account_id == aid,
                grant.c.node_id.in_(path),
                grant.c.revoked_at.is_(None),
            )
        )
        .mappings()
        .all()
    )
    for role in ("chief", "direction_lead", "project_lead"):
        if any(g.role == role for g in gs):
            return role, set()
    if gs:
        return "project_member", {s for g in gs for s in g.sections}
    return None, set()


def access(db, tid, aid, wid):
    b = project_for_workspace(db, tid, wid)
    w = find(db, ws, tenant_id=tid, id=wid)
    if not b or not w:
        return frozenset()
    role, sections = role_for(db, tid, aid, b.node_id)
    if not role:
        return frozenset()
    rights = set(READ) | {"members:read", "assignable"}
    if role in ("chief", "direction_lead", "project_lead", "operator"):
        rights |= MANAGE - {"transfer"}
        if role in ("chief", "direction_lead"):
            rights |= {"accept", "shift", "dilts:admin", "dilts:anonymous"}
        if role == "operator":
            rights -= {"report", "dilts:completion"}
    else:
        rights |= {"comment", "dilts:own"}
        rights |= {
            k + ":write"
            for k in sections
            if k in ("structure", "gantt", "issues", "budget")
        }
        if "budget" in sections:
            rights.add("budget:read")
        if "report" in sections:
            rights.add("report:own")
    if w.status == "archived":
        rights &= READ | {
            "budget:read",
            "members:read",
            "export",
            "dilts:anonymous",
            "dilts:completion",
            "dilts:own",
        }
    return frozenset(rights)


def approvers(db, tid, wid):
    return [
        aid
        for aid in db.scalars(
            select(org.c.account_id).where(
                org.c.tenant_id == tid, org.c.status == "active"
            )
        )
        if "accept" in access(db, tid, aid, wid)
    ]
