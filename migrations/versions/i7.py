"""Add local credentials without altering existing Yandex identities."""

from alembic import op

from app.schema_007 import credential, meta

revision = "007"
down_revision = "006"


def upgrade():
    meta.create_all(op.get_bind(), tables=[credential], checkfirst=False)


def downgrade():
    raise RuntimeError("Restore a verified pre-007 snapshot")
