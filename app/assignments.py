from sqlalchemy import select

from .access import check
from .schema_005 import issue, plan
from .schema_010 import item


def require_unassigned(c, aid, workspace_id=None):
    for t, col in [(item, item.c.assignee_id), (issue, issue.c.owner_id)]:
        q = (
            select(t.c.id)
            .join(
                plan, (plan.c.id == t.c.plan_id) & (plan.c.tenant_id == t.c.tenant_id)
            )
            .where(t.c.tenant_id == c.tid, col == aid, t.c.deleted_at.is_(None))
        )
        if workspace_id:
            q = q.where(plan.c.workspace_id == workspace_id)
        check(
            not c.db.scalar(q.limit(1)),
            409,
            "Сначала снимите назначения исполнителя и владельца рисков",
        )
