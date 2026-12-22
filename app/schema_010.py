"""010: item purchase lines, protected by the existing budget ACL."""

from sqlalchemy import JSON, Column, MetaData

from .schema_009 import meta as prior

meta = MetaData()
for table in prior.sorted_tables:
    table.to_metadata(meta)
item = meta.tables["plan_item"]
item.append_column(Column("purchases", JSON(none_as_null=True), nullable=True))
