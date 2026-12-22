from alembic import context

from app.db import engine
from app.schema_010 import meta

with engine.begin() as c:
    context.configure(connection=c, target_metadata=meta, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()
