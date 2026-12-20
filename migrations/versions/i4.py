from alembic import op

from app.schema_004 import added, meta

revision = "004"
down_revision = "003"


def upgrade():
    db = op.get_bind()
    meta.create_all(db, tables=added, checkfirst=False)
    if db.dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(f"""CREATE TRIGGER version_no_{action} BEFORE {action} ON plan_version
   BEGIN SELECT RAISE(ABORT,'immutable plan version'); END""")
    elif db.dialect.name == "postgresql":
        op.execute(
            "CREATE TRIGGER version_guard BEFORE UPDATE OR DELETE ON plan_version FOR EACH ROW EXECUTE FUNCTION deny_audit()"
        )


def downgrade():
    raise RuntimeError("D53: restore a verified snapshot")
