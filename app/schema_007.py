"""Approved local login supplement; credentials are global like account."""

from sqlalchemy import (
    Boolean,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
)

from .schema_006 import meta as prior

meta = MetaData()
for t in prior.sorted_tables:
    t.to_metadata(meta)

credential = Table(
    "local_credential",
    meta,
    Column("id", String, ForeignKey("account.id"), primary_key=True),
    Column("tenant_id", String, nullable=True),
    Column("version", Integer, nullable=False, default=1),
    Column("login", String, nullable=False, unique=True),
    Column("password_hash", String, nullable=False),
    Column("must_change", Boolean, nullable=False, default=True),
)
Index("ix_local_credential_scope", credential.c.tenant_id, credential.c.login)
