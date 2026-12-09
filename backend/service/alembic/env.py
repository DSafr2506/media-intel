from alembic import context
from sqlalchemy import engine_from_config, pool
from backend.service.schema import metadata

config = context.config


def run_migrations(connection):
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()


provided = config.attributes.get("connection")
if provided is not None:
    run_migrations(provided)
else:
    engine = engine_from_config(
        config.get_section(config.config_ini_section),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with engine.connect() as connection:
        run_migrations(connection)
