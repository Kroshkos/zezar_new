"""Clean 2 → Clean 3: transfer each misplaced budget to a new activity.

Offline migration: never changes existing execution stages, statuses or acceptance history.
Only live, bound plans are processed; soft-deleted rows and snapshots are historical.
"""

from time import time_ns

from sqlalchemy import select

from .domain import COST
from .schema_001 import audit, uid
from .schema_003 import activity
from .schema_005 import plan
from .schema_008 import binding, node, task_binding
from .schema_010 import item

ACTOR = "migration:011"
TASK_NAME = "Перенесённая смета проекта"


def migrate(db):
    changed = 0
    for b in db.execute(select(binding)).mappings().all():
        tid, pid = b.tenant_id, b.plan_id
        p = db.execute(select(plan).filter_by(tenant_id=tid, id=pid)).mappings().one()
        scope = (
            item.c.tenant_id == tid,
            item.c.plan_id == pid,
            item.c.deleted_at.is_(None),
        )
        nodes = {r.id: r for r in db.execute(select(item).where(*scope)).mappings()}
        sources = [
            r
            for r in nodes.values()
            if r.kind != "activity" and (r.cost_plan or r.cost_fact or r.purchases)
        ]
        if not sources:
            continue

        def new_task(subgoal):
            """One dedicated task for the old project-level budget."""
            nid, iid = uid(), uid()
            map_slot = (
                max(
                    list(
                        db.scalars(
                            select(node.c.slot).where(
                                node.c.tenant_id == tid,
                                node.c.parent_id == b.node_id,
                                node.c.deleted_at.is_(None),
                            )
                        )
                    )
                    or [0]
                )
                + 1
            )
            item_slot = (
                max(
                    list(
                        db.scalars(
                            select(item.c.slot).where(
                                *scope,
                                item.c.kind == "task",
                                item.c.parent_id == subgoal.id,
                            )
                        )
                    )
                    or [-1]
                )
                + 1
            )
            db.execute(
                node.insert().values(
                    id=nid,
                    tenant_id=tid,
                    parent_id=b.node_id,
                    level=3,
                    slot=map_slot,
                    title=TASK_NAME,
                )
            )
            db.execute(
                node.update()
                .where(node.c.tenant_id == tid, node.c.id == b.node_id)
                .values(version=node.c.version + 1)
            )
            db.execute(
                item.insert().values(
                    id=iid,
                    tenant_id=tid,
                    plan_id=pid,
                    author_id=ACTOR,
                    kind="task",
                    name=TASK_NAME,
                    parent_id=subgoal.id,
                    slot=item_slot,
                )
            )
            db.execute(
                task_binding.insert().values(
                    tenant_id=tid,
                    node_id=nid,
                    binding_id=b.id,
                    plan_id=pid,
                    item_id=iid,
                )
            )
            return iid

        for r in sources:
            if r.kind == "task":
                task = r.id
            elif r.kind == "subgoal":
                task = new_task(r)
            elif r.kind == "milestone":
                parent = nodes.get(r.parent_id)
                if (
                    not parent
                    or parent.kind != "activity"
                    or parent.parent_id not in nodes
                    or nodes[parent.parent_id].kind != "task"
                ):
                    raise RuntimeError(
                        "Нарушено дерево: невозможно безопасно перенести смету вехи"
                    )
                task = parent.parent_id
            else:
                raise RuntimeError("Неизвестный тип исходной сметы")
            before = {k: r[k] for k in COST}
            aid = uid()
            db.execute(
                item.insert().values(
                    id=aid,
                    tenant_id=tid,
                    plan_id=pid,
                    author_id=ACTOR,
                    kind="activity",
                    name="Перенесённая смета: " + r.name,
                    parent_id=task,
                    kanban_stage="planned" if p.kanban_enabled else None,
                    **before,
                )
            )
            db.execute(
                item.update()
                .where(
                    item.c.tenant_id == tid, item.c.plan_id == pid, item.c.id == r.id
                )
                .values(
                    cost_plan=0,
                    cost_fact=0,
                    cost_type="one_time",
                    recurrence_period=None,
                    recurrence_count=None,
                    purchases=None,
                    version=item.c.version + 1,
                )
            )
            # Restricted journal contains the original budget and new activity ID.
            db.execute(
                activity.insert().values(
                    tenant_id=tid,
                    workspace_id=p.workspace_id,
                    plan_id=pid,
                    actor_id=ACTOR,
                    created=time_ns(),
                    action="budget.migrate",
                    target_kind="plan_item",
                    target_id=r.id,
                    before_json=before,
                    after_json={"migrated_to": aid},
                    restricted=True,
                )
            )
            db.execute(
                audit.insert().values(
                    tenant_id=tid,
                    actor_id=ACTOR,
                    action="budget.migrate",
                    target=r.id,
                    meta_json={"destination_id": aid, "plan_id": pid},
                    at=time_ns(),
                )
            )
            changed += 1
        db.execute(
            plan.update()
            .where(plan.c.tenant_id == tid, plan.c.id == pid)
            .values(revision=plan.c.revision + 1)
        )
    return changed
