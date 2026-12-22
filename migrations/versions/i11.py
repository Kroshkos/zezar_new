"""Normalize existing Clean budgets to activity-level amounts."""

from alembic import op

from app.harada_acl import clean
from app.legacy_budget_migration import migrate

revision = "011"
down_revision = "010"


def upgrade():
    if clean():
        migrate(op.get_bind())


def downgrade():
    raise RuntimeError(
        "Use verified pre-upgrade backup; migration preserves provenance"
    )
