"""First additive Harada slice. Existing execution records are not transformed."""

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Index,
    MetaData,
    Table,
)
from sqlalchemy import Column as C
from sqlalchemy import ForeignKeyConstraint as FK
from sqlalchemy import Integer as I
from sqlalchemy import String as S
from sqlalchemy import UniqueConstraint as U

from .schema_001 import uid
from .schema_007 import meta as prior

meta = MetaData()
for t in prior.sorted_tables:
    t.to_metadata(meta)


def scoped(name, *columns):
    return Table(
        name,
        meta,
        C("id", S, primary_key=True, default=uid),
        C("tenant_id", S, nullable=False),
        C("version", I, nullable=False, default=1),
        *columns,
    )


node = scoped(
    "harada_node",
    C("parent_id", S),
    C("level", I, nullable=False),
    C("slot", I),
    C("year", I),
    C("title", S, nullable=False),
    C("description", S, nullable=False, default=""),
    C("responsible", S, nullable=False, default=""),
    C("start", S),
    C("end", S),
    C("map_status", S),
    C("notes", S, nullable=False, default=""),
    C("extras", JSON, nullable=False, default=dict),
    C("deleted_at", BigInteger),
    FK(["tenant_id"], ["tenant.id"]),
    FK(["tenant_id", "parent_id"], ["harada_node.tenant_id", "harada_node.id"]),
    U("tenant_id", "id"),
    CheckConstraint(
        "(level=0 AND parent_id IS NULL AND slot IS NULL AND year IS NOT NULL) OR "
        "(level BETWEEN 1 AND 3 AND parent_id IS NOT NULL AND slot>=1 AND year IS NULL)"
    ),
)
Index("ix_harada_node_scope", node.c.tenant_id, node.c.parent_id, node.c.deleted_at)
Index(
    "uq_harada_root_year",
    node.c.tenant_id,
    node.c.year,
    unique=True,
    sqlite_where=(node.c.level == 0) & node.c.deleted_at.is_(None),
    postgresql_where=(node.c.level == 0) & node.c.deleted_at.is_(None),
)
Index(
    "uq_harada_sibling_slot",
    node.c.tenant_id,
    node.c.parent_id,
    node.c.slot,
    unique=True,
    sqlite_where=node.c.deleted_at.is_(None),
    postgresql_where=node.c.deleted_at.is_(None),
)

grant = scoped(
    "harada_grant",
    C("account_id", S, nullable=False),
    C("node_id", S, nullable=False),
    C("role", S, nullable=False),
    C("sections", JSON, nullable=False, default=list),
    C("revoked_at", BigInteger),
    FK(
        ["tenant_id", "account_id"],
        ["org_membership.tenant_id", "org_membership.account_id"],
    ),
    FK(["tenant_id", "node_id"], ["harada_node.tenant_id", "harada_node.id"]),
    CheckConstraint(
        "role IN ('chief','direction_lead','project_lead','project_member')"
    ),
)
Index(
    "ix_harada_grant_scope", grant.c.tenant_id, grant.c.account_id, grant.c.revoked_at
)
Index(
    "uq_harada_grant",
    grant.c.tenant_id,
    grant.c.node_id,
    grant.c.account_id,
    grant.c.role,
    unique=True,
    sqlite_where=grant.c.revoked_at.is_(None),
    postgresql_where=grant.c.revoked_at.is_(None),
)

relation = scoped(
    "harada_relation",
    C("source_id", S, nullable=False),
    C("target_id", S, nullable=False),
    C("kind", S, nullable=False),
    FK(["tenant_id", "source_id"], ["harada_node.tenant_id", "harada_node.id"]),
    FK(["tenant_id", "target_id"], ["harada_node.tenant_id", "harada_node.id"]),
    U("tenant_id", "source_id", "target_id", "kind"),
    CheckConstraint("source_id<>target_id AND kind IN ('result','related','same')"),
)
Index("ix_harada_relation_scope", relation.c.tenant_id, relation.c.source_id)

# Explicit reconciliation references only. No silent movement, split or status mutation.
binding = scoped(
    "harada_binding",
    C("node_id", S, nullable=False),
    C("plan_id", S, nullable=False),
    FK(["tenant_id", "node_id"], ["harada_node.tenant_id", "harada_node.id"]),
    FK(["tenant_id", "plan_id"], ["plan.tenant_id", "plan.id"]),
    U("tenant_id", "node_id"),
    U("tenant_id", "plan_id"),
    U("tenant_id", "id", "plan_id"),
)
Index("ix_harada_binding_scope", binding.c.tenant_id, binding.c.plan_id)

task_binding = scoped(
    "harada_task_binding",
    C("node_id", S, nullable=False),
    C("binding_id", S, nullable=False),
    C("plan_id", S, nullable=False),
    C("item_id", S, nullable=False),
    FK(["tenant_id", "node_id"], ["harada_node.tenant_id", "harada_node.id"]),
    FK(
        ["tenant_id", "binding_id", "plan_id"],
        ["harada_binding.tenant_id", "harada_binding.id", "harada_binding.plan_id"],
    ),
    FK(
        ["tenant_id", "plan_id", "item_id"],
        ["plan_item.tenant_id", "plan_item.plan_id", "plan_item.id"],
    ),
    U("tenant_id", "node_id"),
    U("tenant_id", "plan_id", "item_id"),
)
Index("ix_harada_task_binding_scope", task_binding.c.tenant_id, task_binding.c.plan_id)
added = [node, grant, relation, binding, task_binding]
