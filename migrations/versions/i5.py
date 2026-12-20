from alembic import op
from sqlalchemy import Column

from app.schema_005 import added, meta, new_columns

revision = "005"
down_revision = "004"


def upgrade():
    for col in new_columns:
        op.add_column(
            "plan_item",
            Column(
                col.name,
                col.type,
                nullable=col.nullable,
                server_default=col.server_default,
            ),
        )
    op.create_index(
        "ix_item_kanban_due",
        "plan_item",
        ["tenant_id", "kind", "kanban_stage", "plan_id", "id"],
    )
    db = op.get_bind()
    meta.create_all(db, tables=added, checkfirst=False)
    for table in ("work_report", "report_attachment", "rework_entry"):
        if db.dialect.name == "sqlite":
            for action in ("UPDATE", "DELETE"):
                op.execute(f"""CREATE TRIGGER {table}_no_{action} BEFORE {action} ON {table}
                BEGIN SELECT RAISE(ABORT,'immutable execution history'); END""")
        elif db.dialect.name == "postgresql":
            op.execute(
                f"CREATE TRIGGER {table}_guard BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION deny_audit()"
            )


def downgrade():
    raise RuntimeError("D53: restore a verified snapshot")
