"""Global deployment marker: this build must never adopt a legacy volume."""

from sqlalchemy import Column, Index, Integer, MetaData, String, Table

from .schema_008 import meta as prior

meta = MetaData()
for t in prior.sorted_tables:
    t.to_metadata(meta)
edition = Table(
    "deployment_edition",
    meta,
    Column("id", String, primary_key=True),
    Column("tenant_id", String),
    Column("version", Integer, nullable=False, default=1),
    Column("name", String, nullable=False),
)
Index("ix_deployment_edition_scope", edition.c.tenant_id, edition.c.name)
