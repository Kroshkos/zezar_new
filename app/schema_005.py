"""И5 / §4.1. plan_item is the canonical stage/status/version; card stores report metadata."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    text,
)

from .schema_001 import uid
from .schema_004 import meta as prior

meta = MetaData()
for t in prior.sorted_tables:
    t.to_metadata(meta)

plan, item, issue, dep, cover = (
    meta.tables[k]
    for k in ("plan", "plan_item", "issue", "item_dependency", "milestone_issue")
)
new_columns = [
    Column("kanban_stage", String),
    Column(
        "rework_flag",
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    ),
    Column(
        "rework_count", Integer, nullable=False, default=0, server_default=text("0")
    ),
    Column(
        "overdue", Boolean, nullable=False, default=False, server_default=text("false")
    ),
]
for col in new_columns:
    item.append_column(col)
Index(
    "ix_item_kanban_due",
    item.c.tenant_id,
    item.c.kind,
    item.c.kanban_stage,
    item.c.plan_id,
    item.c.id,
)


def need(name, t=String):
    return Column(name, t, nullable=False)


def base(name, *cols):
    return Table(
        name,
        meta,
        Column("id", String, primary_key=True, default=uid),
        need("tenant_id"),
        Column("version", Integer, nullable=False, default=1),
        UniqueConstraint("tenant_id", "id"),
        *cols,
    )


def plan_fk():
    return ForeignKeyConstraint(["tenant_id", "plan_id"], ["plan.tenant_id", "plan.id"])


def card_fk():
    return ForeignKeyConstraint(
        ["tenant_id", "plan_id", "item_id"],
        ["plan_item.tenant_id", "plan_item.plan_id", "plan_item.id"],
    )


card = base(
    "kanban_card",
    need("plan_id"),
    need("item_id"),
    card_fk(),
    UniqueConstraint("tenant_id", "plan_id", "item_id"),
    Column("report_submitted_at", BigInteger),
    Column("accepted_at", BigInteger),
    Column("accepted_by", String),
    Column("last_rejected_at", BigInteger),
    Column("last_rejected_by", String),
)
report = base(
    "work_report",
    need("plan_id"),
    need("item_id"),
    card_fk(),
    need("author_id"),
    need("text"),
    need("attempt", Integer),
    need("submitted_at", BigInteger),
    UniqueConstraint("tenant_id", "plan_id", "item_id", "attempt"),
)
report_file = base(
    "report_attachment",
    need("report_id"),
    need("attachment_id"),
    ForeignKeyConstraint(
        ["tenant_id", "report_id"], ["work_report.tenant_id", "work_report.id"]
    ),
    ForeignKeyConstraint(
        ["tenant_id", "attachment_id"], ["attachment.tenant_id", "attachment.id"]
    ),
    UniqueConstraint("tenant_id", "report_id", "attachment_id"),
)
rework = base(
    "rework_entry",
    need("plan_id"),
    need("item_id"),
    card_fk(),
    need("attempt", Integer),
    need("rejected_by"),
    need("reason"),
    need("shift_days", Integer),
    need("created_at", BigInteger),
    need("led_to_block", Boolean),
    UniqueConstraint("tenant_id", "plan_id", "item_id", "attempt"),
)
dilts_session = base(
    "dilts_session",
    need("plan_id"),
    plan_fk(),
    need("item_id"),
    card_fk(),
    need("attempt", Integer),
    need("deadline_at", BigInteger),
    need("created_by"),
    need("created_at", BigInteger),
    Column("solved_at", BigInteger),
    Column("rerun_comment", String),
    Column("closed_at", BigInteger),
    Column("unblocked_by", String),
    UniqueConstraint("tenant_id", "plan_id", "attempt"),
)
board_settings = base(
    "board_settings",
    need("workspace_id"),
    need("owner_key"),
    ForeignKeyConstraint(
        ["tenant_id", "workspace_id"], ["workspace.tenant_id", "workspace.id"]
    ),
    UniqueConstraint("tenant_id", "workspace_id", "owner_key"),
    Column("show_planned", Boolean, nullable=True),
    Column("show_done", Boolean, nullable=True),
)
for t in (card, report, rework, dilts_session):
    Index("ix_" + t.name + "_scope", t.c.tenant_id, t.c.plan_id, t.c.item_id)
Index("ix_report_file_scope", report_file.c.tenant_id, report_file.c.report_id)
Index(
    "ix_board_settings_scope", board_settings.c.tenant_id, board_settings.c.workspace_id
)
added = [card, report, report_file, rework, dilts_session, board_settings]
