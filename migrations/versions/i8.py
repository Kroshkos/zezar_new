"""Add Harada map and explicit reconciliation tables, preserving revision 007."""

from alembic import op

from app.schema_008 import added, meta

revision = "008"
down_revision = "007"


def upgrade():
    meta.create_all(op.get_bind(), tables=added, checkfirst=False)


def downgrade():
    raise RuntimeError("Restore a verified pre-008 snapshot")
