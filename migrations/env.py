from alembic import context
from app.storage.db import database
from app.storage.models import Base

engine = database(context.config.attributes.get("db"))
with engine.connect() as connection:
    context.configure(
        connection=connection, target_metadata=Base.metadata, render_as_batch=True
    )
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
