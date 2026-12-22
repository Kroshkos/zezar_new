"""Seal the database as clean Harada. No data migration from older releases."""

from alembic import op
from sqlalchemy import func, select

from app.harada_acl import clean
from app.schema_001 import account, tenant
from app.schema_009 import edition, meta

revision = "009"
down_revision = "008"


def upgrade():
    db = op.get_bind()
    if clean():
        if any(
            db.scalar(select(func.count()).select_from(t)) for t in (account, tenant)
        ):
            raise RuntimeError(
                "Новая версия требует пустой базы; старые данные не переносятся"
            )
    meta.create_all(db, tables=[edition], checkfirst=False)
    db.execute(
        edition.insert().values(
            id="edition", name="harada-clean" if clean() else "legacy-test"
        )
    )


def downgrade():
    raise RuntimeError("Use an independent volume")
