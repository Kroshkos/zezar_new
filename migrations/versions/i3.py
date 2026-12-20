from alembic import op

from app.schema_003 import added, meta

revision = "003"
down_revision = "002"


def upgrade():
    meta.create_all(op.get_bind(), tables=added, checkfirst=False)


def downgrade():
    raise RuntimeError("D53: restore a verified snapshot")
