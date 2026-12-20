"""И2, §4.1. Isolate the frozen 001 metadata from 002."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Index,
    MetaData,
    Table,
    text,
)
from sqlalchemy import Column as C
from sqlalchemy import ForeignKeyConstraint as FK
from sqlalchemy import Integer as I
from sqlalchemy import String as S
from sqlalchemy import UniqueConstraint as U

from .schema_001 import meta as previous
from .schema_001 import uid

meta = MetaData()
for old in previous.sorted_tables:
    old.to_metadata(meta)


def req(name, t=S):
    return C(name, t, nullable=False)


def scoped(name, *fields):
    return Table(
        name,
        meta,
        C("id", S, primary_key=True, default=uid),
        req("tenant_id"),
        C("version", I, nullable=False, default=1),
        *fields,
    )


plan = scoped(
    "plan",
    req("workspace_id"),
    req("name"),
    C("goal", S, nullable=False, default=""),
    C("revision", I, nullable=False, default=1),
    C("status", S, nullable=False, default="active"),
    C("kanban_enabled", Boolean, nullable=False, default=False),
    C("active_version_id", S),
    req("author_id"),
    FK(["tenant_id", "workspace_id"], ["workspace.tenant_id", "workspace.id"]),
    U("tenant_id", "id"),
    CheckConstraint("status IN ('active','blocked','archived')"),
)
Index("ix_plan_scope", plan.c.tenant_id, plan.c.workspace_id, plan.c.status)


def link(field, target="plan_item"):
    return FK(
        ["tenant_id", "plan_id", field],
        [target + ".tenant_id", target + ".plan_id", target + ".id"],
    )


def entity(name, *fields):
    return scoped(
        name,
        req("plan_id"),
        C("deleted_at", BigInteger),
        req("author_id"),
        FK(["tenant_id", "plan_id"], ["plan.tenant_id", "plan.id"]),
        U("tenant_id", "plan_id", "id"),
        *fields,
    )


item = entity(
    "plan_item",
    req("kind"),
    req("name"),
    C("parent_id", S),
    link("parent_id"),
    C("slot", I),
    C("milestone_type", S),
    C("status", S, nullable=False, default="not_started"),
    C("reason", S),
    C("assignee_id", S),
    C("start", S),
    C("end", S),
    C("fact_start", S),
    C("fact_end", S),
    C("cost_plan", BigInteger, default=0, nullable=False),
    C("cost_fact", BigInteger, default=0, nullable=False),
    C("cost_type", S, default="one_time", nullable=False),
    C("recurrence_period", S),
    C("recurrence_count", I),
    CheckConstraint(
        "(kind IN ('subgoal','task') AND slot IS NOT NULL AND slot BETWEEN 0 AND 7) OR (kind IN ('activity','milestone') AND slot IS NULL)"
    ),
    CheckConstraint("(parent_id IS NULL) = (kind='subgoal')"),
    CheckConstraint(
        "status <> 'blocked' OR (reason IS NOT NULL AND length(trim(reason))>0)"
    ),
)
for kind in ("subgoal", "task"):
    where = text("deleted_at IS NULL AND kind='" + kind + "'")
    Index(
        "uq_" + kind + "_slot",
        item.c.tenant_id,
        item.c.plan_id,
        *([item.c.parent_id] if kind == "task" else []),
        item.c.slot,
        unique=True,
        sqlite_where=where,
        postgresql_where=where,
    )
issue = entity(
    "issue",
    req("name"),
    req("severity"),
    C("owner_id", S),
    C("status", S, nullable=False, default="open"),
)
dep = entity(
    "item_dependency",
    req("item_id"),
    req("depends_on_id"),
    link("item_id"),
    link("depends_on_id"),
)
cover = entity(
    "milestone_issue",
    req("milestone_id"),
    req("issue_id"),
    link("milestone_id"),
    link("issue_id", "issue"),
)
for t, a, b in [(dep, "item_id", "depends_on_id"), (cover, "milestone_id", "issue_id")]:
    live = text("deleted_at IS NULL")
    Index(
        "uq_live_" + t.name,
        t.c.tenant_id,
        t.c.plan_id,
        t.c[a],
        t.c[b],
        unique=True,
        sqlite_where=live,
        postgresql_where=live,
    )
added = [plan, item, issue, dep, cover]
