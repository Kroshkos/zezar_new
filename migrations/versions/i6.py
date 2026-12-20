from time import time

from alembic import op
from sqlalchemy import Column, select

from app import events
from app.dilts_core import seed_roster
from app.schema_005 import plan
from app.schema_006 import added, dilts_session, meta, session_columns

revision = "006"
down_revision = "005"


def upgrade():
    for col in session_columns:
        op.add_column(
            "dilts_session",
            Column(
                col.name,
                col.type,
                nullable=col.nullable,
                server_default=col.server_default,
            ),
        )
    db = op.get_bind()
    meta.create_all(db, tables=added, checkfirst=False)
    at = int(time())
    rows = (
        db.execute(
            select(dilts_session)
            .join(
                plan,
                (plan.c.tenant_id == dilts_session.c.tenant_id)
                & (plan.c.id == dilts_session.c.plan_id),
            )
            .where(plan.c.status == "blocked", dilts_session.c.closed_at.is_(None))
        )
        .mappings()
        .all()
    )
    for s in rows:
        db.execute(
            dilts_session.update()
            .where(dilts_session.c.tenant_id == s.tenant_id, dilts_session.c.id == s.id)
            .values(
                created_at=at,
                deadline_at=at + 86400,
                solved_at=None,
                version=s.version + 1,
            )
        )
        ids = seed_roster(db, s.tenant_id, s.plan_id, s.id, at)
        wid = db.scalar(
            select(plan.c.workspace_id).where(
                plan.c.tenant_id == s.tenant_id, plan.c.id == s.plan_id
            )
        )
        for aid in ids:
            events.send(
                db,
                s.tenant_id,
                aid,
                "dilts_assigned",
                wid,
                s.plan_id,
                payload={"session_id": s.id},
            )
    # Submitted answers and participants must not be purged; no runtime deletion path.
    if db.dialect.name == "sqlite":
        for name in ("dilts_session", "dilts_participant", "dilts_answer"):
            op.execute(f"""CREATE TRIGGER {name}_no_delete BEFORE DELETE ON {name}
            BEGIN SELECT RAISE(ABORT,'D53/DL-18: immutable history'); END""")
        op.execute("""CREATE TRIGGER dilts_answer_submitted_guard BEFORE UPDATE ON dilts_answer
        WHEN OLD.submitted_at IS NOT NULL BEGIN SELECT RAISE(ABORT,'submitted answer immutable'); END""")
    elif db.dialect.name == "postgresql":
        for name in ("dilts_session", "dilts_participant", "dilts_answer"):
            op.execute(
                f"CREATE TRIGGER {name}_no_delete BEFORE DELETE ON {name} FOR EACH ROW EXECUTE FUNCTION deny_audit()"
            )


def downgrade():
    raise RuntimeError("D53: restore a verified snapshot")
