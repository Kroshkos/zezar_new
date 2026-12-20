"""И4 schema; 001–003 remain immutable."""

from sqlalchemy import JSON, BigInteger, Boolean, Index, Integer, MetaData, Table
from sqlalchemy import Column as C
from sqlalchemy import ForeignKeyConstraint as Ref
from sqlalchemy import String as S

from .schema_001 import uid
from .schema_003 import meta as prior

meta = MetaData()
for t in prior.sorted_tables:
    t.to_metadata(meta)


def base(name, *cols, global_scope=False):
    t = Table(
        name,
        meta,
        C("id", S, primary_key=True, default=uid),
        C("tenant_id", S, nullable=global_scope),
        C("version", Integer, nullable=False, default=1),
        *cols,
    )
    return t


def req(name, t=S):
    return C(name, t, nullable=False)


def plan_ref():
    return Ref(["tenant_id", "plan_id"], ["plan.tenant_id", "plan.id"])


version = base(
    "plan_version",
    req("plan_id"),
    plan_ref(),
    req("name"),
    req("snapshot_json", JSON),
    req("is_baseline", Boolean),
    req("created_by"),
    req("created_at", BigInteger),
    C("approved_by", S),
    C("approved_at", BigInteger),
    C("restored_from", S),
)
Index("ix_version_scope", version.c.tenant_id, version.c.plan_id, version.c.created_at)
import_job = base(
    "import_job",
    req("plan_id"),
    plan_ref(),
    req("actor_id"),
    req("report", JSON),
    req("created_at", BigInteger),
)
Index("ix_import_scope", import_job.c.tenant_id, import_job.c.plan_id)
maintenance = base(
    "maintenance", req("enabled", Boolean), req("message"), global_scope=True
)
Index("ix_maintenance_scope", maintenance.c.tenant_id, maintenance.c.id)
added = [version, import_job, maintenance]
