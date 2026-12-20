"""И6: independent metadata and durable attempt-scoped drafts/participants."""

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
from .schema_005 import meta as prior

meta = MetaData()
for t in prior.sorted_tables:
    t.to_metadata(meta)
dilts_session = meta.tables["dilts_session"]
session_columns = [
    Column(
        "reminder_mask", Integer, nullable=False, default=0, server_default=text("0")
    ),
    Column("escalated_deadline", BigInteger),
]
for col in session_columns:
    dilts_session.append_column(col)


def base(name, *cols):
    return Table(
        name,
        meta,
        Column("id", String, primary_key=True, default=uid),
        Column("tenant_id", String, nullable=False),
        Column("version", Integer, nullable=False, default=1),
        *cols,
    )


participant = base(
    "dilts_participant",
    Column("session_id", String, nullable=False),
    Column("account_id", String, nullable=False),
    Column("obliged", Boolean, nullable=False, default=True),
    Column("excluded", Boolean, nullable=False, default=False),
    Column("exclude_reason", String),
    Column("submitted_at", BigInteger),
    ForeignKeyConstraint(
        ["tenant_id", "session_id"], ["dilts_session.tenant_id", "dilts_session.id"]
    ),
    UniqueConstraint("tenant_id", "session_id", "account_id"),
)
answer = base(
    "dilts_answer",
    Column("session_id", String, nullable=False),
    Column("account_id", String, nullable=False),
    Column("level", String, nullable=False),
    Column("text", String, nullable=False),
    Column("chars", Integer, nullable=False),
    Column("updated_at", BigInteger, nullable=False),
    Column("submitted_at", BigInteger),
    ForeignKeyConstraint(
        ["tenant_id", "session_id", "account_id"],
        [
            "dilts_participant.tenant_id",
            "dilts_participant.session_id",
            "dilts_participant.account_id",
        ],
    ),
    UniqueConstraint("tenant_id", "session_id", "account_id", "level"),
)
Index(
    "ix_dilts_participant_scope",
    participant.c.tenant_id,
    participant.c.session_id,
    participant.c.account_id,
)
Index(
    "ix_dilts_answer_scope",
    answer.c.tenant_id,
    answer.c.session_id,
    answer.c.account_id,
)
added = [participant, answer]
