"""Add purchase lines without changing existing budget amounts."""

from alembic import op
from sqlalchemy import JSON, Column

revision = "010"
down_revision = "009"


def upgrade():
    op.add_column(
        "plan_item", Column("purchases", JSON(none_as_null=True), nullable=True)
    )


def downgrade():
    raise RuntimeError("Restore a verified backup instead")
