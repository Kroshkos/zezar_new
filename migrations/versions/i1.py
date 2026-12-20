from alembic import op

from app.schema_001 import meta

revision = "001"
down_revision = None


def upgrade():
    db = op.get_bind()
    meta.create_all(db, checkfirst=False)
    if db.dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(f"""CREATE TRIGGER audit_no_{action} BEFORE {action} ON audit
    BEGIN SELECT RAISE(ABORT,'immutable audit'); END""")
    elif db.dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION deny_audit() RETURNS trigger LANGUAGE plpgsql AS $$
  BEGIN RAISE EXCEPTION 'immutable audit'; END; $$""")
        op.execute(
            "CREATE TRIGGER audit_guard BEFORE UPDATE OR DELETE ON audit FOR EACH ROW EXECUTE FUNCTION deny_audit()"
        )
    else:
        raise RuntimeError("Unsupported database")


def downgrade():
    raise RuntimeError("D53/D58: restore a verified snapshot")
