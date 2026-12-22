"""Create and maintain execution records from a fresh Harada map."""

from sqlalchemy import select

from .access import check, now, one
from .assignments import require_unassigned
from .harada_acl import role_for
from .schema_001 import member, org, uid, ws
from .schema_004 import version as snapshot
from .schema_005 import issue, plan
from .schema_008 import binding, node, task_binding
from .schema_010 import item


def bound_plan(c, project):
    b = one(c.db, binding, tenant_id=c.tid, node_id=project)
    check(b, 404, "Проект не связан с исполнением")
    return b, one(c.db, plan, tenant_id=c.tid, id=b.plan_id)


def project(c, project_id):
    n = one(c.db, node, tenant_id=c.tid, id=project_id)
    c.quota(ws)
    wid, pid, gid = uid(), uid(), uid()
    c.db.execute(
        ws.insert().values(
            id=wid, tenant_id=c.tid, type="project", name=n.title, created_by=c.uid
        )
    )
    c.db.execute(
        plan.insert().values(
            id=pid,
            tenant_id=c.tid,
            workspace_id=wid,
            name=n.title,
            goal=n.description,
            author_id=c.uid,
        )
    )
    # Internal grouping is deliberately not a new map level. It accommodates all tasks.
    c.db.execute(
        item.insert().values(
            id=gid,
            tenant_id=c.tid,
            plan_id=pid,
            author_id=c.uid,
            kind="subgoal",
            name="Задачи проекта",
            slot=0,
        )
    )
    c.db.execute(binding.insert().values(tenant_id=c.tid, node_id=n.id, plan_id=pid))
    sync(c, n.id)
    c.log("harada.execution.create", pid)


def task(c, task_id):
    n = one(c.db, node, tenant_id=c.tid, id=task_id)
    b, p = bound_plan(c, n.parent_id)
    check(p.status == "active", 423, "План заблокирован или архивирован")
    g = one(c.db, item, tenant_id=c.tid, plan_id=p.id, kind="subgoal", deleted_at=None)
    iid = uid()
    # Execution slot is independent of visual ordering; pick next unused value.
    last = max(
        list(
            c.db.scalars(
                select(item.c.slot).where(
                    item.c.tenant_id == c.tid,
                    item.c.plan_id == p.id,
                    item.c.kind == "task",
                    item.c.deleted_at.is_(None),
                )
            )
        )
        or [-1]
    )
    c.db.execute(
        item.insert().values(
            id=iid,
            tenant_id=c.tid,
            plan_id=p.id,
            author_id=c.uid,
            kind="task",
            parent_id=g.id,
            slot=last + 1,
            name=n.title,
            start=n.start,
            end=n.end,
        )
    )
    c.db.execute(
        task_binding.insert().values(
            tenant_id=c.tid, node_id=n.id, binding_id=b.id, plan_id=p.id, item_id=iid
        )
    )
    c.db.execute(
        plan.update()
        .where(plan.c.tenant_id == c.tid, plan.c.id == p.id)
        .values(revision=plan.c.revision + 1)
    )
    c.log("harada.execution.task", iid)


def sync(c, project_id):
    """Project roster projection for assignment and Dilts. Revocation may not orphan assignments."""
    b, p = bound_plan(c, project_id)
    desired = {}
    for aid in c.db.scalars(
        select(org.c.account_id).where(
            org.c.tenant_id == c.tid, org.c.status == "active"
        )
    ):
        role, sections = role_for(c.db, c.tid, aid, project_id)
        if not role or role == "operator":
            continue
        if role in ("chief", "direction_lead", "project_lead"):
            desired[aid] = dict(
                ws_role="ws_manager", can_edit_budget=False, sections=[], export=False
            )
        else:
            desired[aid] = dict(
                ws_role="ws_editor" if sections else "ws_viewer",
                can_edit_budget="budget" in sections,
                sections=sorted(sections & {"structure", "gantt", "issues"}),
                export=False,
            )
    old = {
        m.account_id: m
        for m in c.db.execute(
            select(member).where(
                member.c.tenant_id == c.tid, member.c.workspace_id == p.workspace_id
            )
        ).mappings()
    }
    for aid, m in old.items():
        if aid not in desired:
            require_unassigned(c, aid, p.workspace_id)
            c.db.execute(
                member.delete().where(member.c.tenant_id == c.tid, member.c.id == m.id)
            )
        else:
            vals = desired.pop(aid)
            if any(m[k] != v for k, v in vals.items()):
                c.db.execute(
                    member.update()
                    .where(member.c.tenant_id == c.tid, member.c.id == m.id)
                    .values(**vals, version=m.version + 1)
                )
    for aid, vals in desired.items():
        c.db.execute(
            member.insert().values(
                tenant_id=c.tid, workspace_id=p.workspace_id, account_id=aid, **vals
            )
        )


def sync_all(c):
    for b in c.db.execute(
        select(binding)
        .join(
            node,
            (node.c.tenant_id == binding.c.tenant_id)
            & (node.c.id == binding.c.node_id),
        )
        .where(binding.c.tenant_id == c.tid, node.c.deleted_at.is_(None))
    ).mappings():
        sync(c, b.node_id)


def mirror_from_map(c, n, changes):
    if n.level == 2:
        b, p = bound_plan(c, n.id)
        check(p.status == "active", 423, "План заблокирован или архивирован")
        values = {}
        if "title" in changes:
            values["name"] = changes["title"]
        if "description" in changes:
            values["goal"] = changes["description"]
        if values:
            c.db.execute(
                plan.update()
                .where(plan.c.tenant_id == c.tid, plan.c.id == p.id)
                .values(**values, revision=p.revision + 1, version=p.version + 1)
            )
            if "name" in values:
                c.db.execute(
                    ws.update()
                    .where(ws.c.tenant_id == c.tid, ws.c.id == p.workspace_id)
                    .values(name=values["name"], version=ws.c.version + 1)
                )
    elif n.level == 3:
        m = one(c.db, task_binding, tenant_id=c.tid, node_id=n.id)
        check(m, 409)
        p = one(c.db, plan, tenant_id=c.tid, id=m.plan_id)
        check(p.status == "active", 423, "План заблокирован или архивирован")
        values = {k: v for k, v in changes.items() if k in ("start", "end")}
        if "title" in changes:
            values["name"] = changes["title"]
        if values:
            from .plans import Plan

            obj = Plan(p.id, c)
            row = obj.get(item, m.item_id)
            obj.validate(values, row)
            obj.update(item, row, row.version, values, mirror=False)
            obj.bump("harada.task.update", row.id)


def mirror_from_execution(p, row, values):
    if row.kind != "task":
        return
    link = one(p.db, task_binding, tenant_id=p.c.tid, plan_id=p.p.id, item_id=row.id)
    check(link, 409, "Задача не связана с картой")
    out = {k: v for k, v in values.items() if k in ("start", "end")}
    if "name" in values:
        out["title"] = values["name"]
    if out:
        p.db.execute(
            node.update()
            .where(node.c.tenant_id == p.c.tid, node.c.id == link.node_id)
            .values(**out, version=node.c.version + 1)
        )


def clear_branch(c, ids):
    """Only branches with no execution records beyond their skeleton may be cleared."""
    for n in c.db.execute(
        select(node).where(node.c.tenant_id == c.tid, node.c.id.in_(ids))
    ).mappings():
        if n.level == 2:
            b, p = bound_plan(c, n.id)
            check(p.status == "active", 423)
            check(
                not c.db.scalar(
                    select(item.c.id)
                    .where(
                        item.c.tenant_id == c.tid,
                        item.c.plan_id == p.id,
                        item.c.kind.in_(["activity", "milestone"]),
                    )
                    .limit(1)
                ),
                409,
                "Есть история исполнения",
            )
            check(
                not c.db.scalar(
                    select(snapshot.c.id)
                    .where(snapshot.c.tenant_id == c.tid, snapshot.c.plan_id == p.id)
                    .limit(1)
                ),
                409,
                "Есть история версий",
            )
            check(
                not c.db.scalar(
                    select(issue.c.id)
                    .where(issue.c.tenant_id == c.tid, issue.c.plan_id == p.id)
                    .limit(1)
                ),
                409,
                "Есть проблемы проекта",
            )
            from .schema_003 import attachment, comment
            from .schema_005 import cover, dep

            for t in (dep, cover, comment, attachment):
                check(
                    not c.db.scalar(
                        select(t.c.id)
                        .where(t.c.tenant_id == c.tid, t.c.plan_id == p.id)
                        .limit(1)
                    ),
                    409,
                    "Есть связанные данные",
                )
            c.db.execute(
                plan.update()
                .where(plan.c.tenant_id == c.tid, plan.c.id == p.id)
                .values(status="archived", version=plan.c.version + 1)
            )
            c.db.execute(
                ws.update()
                .where(ws.c.tenant_id == c.tid, ws.c.id == p.workspace_id)
                .values(status="archived", version=ws.c.version + 1)
            )
        if n.level == 3:
            m = one(c.db, task_binding, tenant_id=c.tid, node_id=n.id)
            p = one(c.db, plan, tenant_id=c.tid, id=m.plan_id)
            check(p.status in ("active", "archived"), 423)
            r = one(c.db, item, tenant_id=c.tid, id=m.item_id)
            check(
                r.status == "not_started"
                and not r.fact_start
                and not r.fact_end
                and not r.cost_fact
                and not r.cost_plan
                and not r.purchases
                and not r.assignee_id,
                409,
                "Есть данные исполнения",
            )
            check(
                not c.db.scalar(
                    select(item.c.id)
                    .where(
                        item.c.tenant_id == c.tid,
                        item.c.plan_id == p.id,
                        item.c.parent_id == r.id,
                    )
                    .limit(1)
                ),
                409,
                "Есть мероприятия или история",
            )
            check(
                not c.db.scalar(
                    select(snapshot.c.id)
                    .where(snapshot.c.tenant_id == c.tid, snapshot.c.plan_id == p.id)
                    .limit(1)
                ),
                409,
                "Есть история версий",
            )
            # Relations/attachments/discussions remain as history; refuse if any plan records exist.
            from .schema_003 import attachment, comment
            from .schema_005 import cover, dep

            for t in (dep, cover, comment, attachment):
                check(
                    not c.db.scalar(
                        select(t.c.id)
                        .where(t.c.tenant_id == c.tid, t.c.plan_id == p.id)
                        .limit(1)
                    ),
                    409,
                    "Есть связанные данные",
                )
            c.db.execute(
                item.update()
                .where(item.c.tenant_id == c.tid, item.c.id == r.id)
                .values(deleted_at=now(), version=r.version + 1)
            )
            c.db.execute(
                plan.update()
                .where(plan.c.tenant_id == c.tid, plan.c.id == p.id)
                .values(revision=plan.c.revision + 1)
            )
