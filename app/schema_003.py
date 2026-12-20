"""§4.1 / §6. Keep migrations 001 and 002 independent."""

from sqlalchemy import JSON, Boolean, Index, MetaData, Table
from sqlalchemy import BigInteger as B
from sqlalchemy import Column as C
from sqlalchemy import ForeignKey as FK
from sqlalchemy import ForeignKeyConstraint as Ref
from sqlalchemy import Integer as I
from sqlalchemy import String as S
from sqlalchemy import UniqueConstraint as Unique

from .schema_001 import uid
from .schema_002 import meta as prior

meta = MetaData()
for t in prior.sorted_tables:
    t.to_metadata(meta)


def col(k, type=S):
    return C(k, type, nullable=False)


def scope(name, *fields, ws=False, global_scope=False):
    t = Table(
        name,
        meta,
        C("id", S, primary_key=True, default=uid),
        C("tenant_id", S, FK("tenant.id"), nullable=global_scope),
        C("version", I, nullable=False, default=1),
        col("created", B),
        *fields,
        Unique("tenant_id", "id"),
    )
    Index(
        "ix_" + name + "_time",
        t.c.tenant_id,
        t.c.workspace_id if ws else t.c.account_id,
        t.c.created,
    )
    return t


def plan_ref():
    return Ref(["tenant_id", "plan_id"], ["plan.tenant_id", "plan.id"])


def ws_ref():
    return Ref(["tenant_id", "workspace_id"], ["workspace.tenant_id", "workspace.id"])


def comment_ref(key="comment_id"):
    return Ref(["tenant_id", key], ["comment.tenant_id", "comment.id"])


def user():
    return C("account_id", S, FK("account.id"), nullable=False)


comment = scope(
    "comment",
    col("workspace_id"),
    ws_ref(),
    col("plan_id"),
    plan_ref(),
    col("target_kind"),
    col("target_id"),
    C("target_field", S),
    C("parent_comment_id", S),
    comment_ref("parent_comment_id"),
    col("author_id"),
    col("body"),
    col("restricted", Boolean),
    C("edited_at", B),
    C("deleted_at", B),
    C("deleted_by", S),
    ws=True,
)
attachment = scope(
    "attachment",
    col("workspace_id"),
    ws_ref(),
    col("comment_id"),
    comment_ref(),
    col("path"),
    col("mime"),
    col("size", B),
    col("filename"),
    C("deleted_at", B),
    C("deleted_by", S),
    ws=True,
)
mention = scope("mention", user(), col("comment_id"), comment_ref(), C("ended", B))
activity = scope(
    "activity",
    col("workspace_id"),
    ws_ref(),
    col("plan_id"),
    plan_ref(),
    col("actor_id"),
    col("action"),
    col("target_kind"),
    col("target_id"),
    col("before_json", JSON),
    col("after_json", JSON),
    col("restricted", Boolean),
    ws=True,
)
Index("ix_activity_plan", activity.c.tenant_id, activity.c.plan_id, activity.c.created)
notice = scope(
    "notification",
    user(),
    C("workspace_id", S),
    ws_ref(),
    C("plan_id", S),
    plan_ref(),
    col("event_type"),
    col("payload_json", JSON),
    col("restricted", Boolean),
    col("in_app", Boolean),
    C("read_at", B),
    col("channel_state"),
    C("attempts", I, default=0),
    C("due", B),
    C("sent_at", B),
)
Index("ix_delivery", notice.c.tenant_id, notice.c.channel_state, notice.c.due)
preferences = scope(
    "notification_settings",
    user(),
    col("settings", JSON),
    Unique("tenant_id", "account_id"),
)
link = scope(
    "telegram_link",
    user(),
    C("digest", S, unique=True),
    col("expires", B),
    C("used", B),
)
added = [comment, attachment, mention, activity, notice, preferences, link]
