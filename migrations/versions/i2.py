from alembic import op

from app.schema_002 import added, meta

revision = "002"
down_revision = "001"


def upgrade():
    meta.create_all(op.get_bind(), tables=added, checkfirst=False)


def downgrade():
    raise RuntimeError("D53: restore a verified snapshot")
