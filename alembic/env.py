from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context
from alembic.operations import ops
from database.database import Base, engine

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Take the database from the same place the bot's engine does (the DB_* variables in .env), rather than from
# alembic.ini, so the CLI and the bot can never disagree about which database is being migrated. Only fills in a url
# that nothing else supplied, so a caller that deliberately points at another database still wins.
# The '%' escape is for ConfigParser, which treats a bare '%' in a value as interpolation.
if not config.get_main_option("sqlalchemy.url", None) :
    config.set_main_option("sqlalchemy.url", engine.url.render_as_string(hide_password=False).replace("%", "%%"))

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def process_revision_directives(context, revision, directives) -> None:
    """Keep autogenerate from writing create_table / drop_table.

    The bot's create_all (main.py) makes every table at startup, before migrations run, so a migration that creates
    one fails on any database the bot has started against, production included. New tables need no migration;
    migrations only alter tables that already exist (see database/migration_helpers.py).
    """
    script = directives[0]
    if script.upgrade_ops is None:
        return
    new_tables = {op_.table_name for op_ in script.upgrade_ops.ops if isinstance(op_, ops.CreateTableOp)}
    if not new_tables:
        return
    print(f"Left out of the migration, create_all makes these tables: {', '.join(sorted(new_tables))}")

    def keep(op_) -> bool:
        if isinstance(op_, (ops.CreateTableOp, ops.DropTableOp)) and op_.table_name in new_tables:
            return False
        if isinstance(op_, (ops.ModifyTableOps, ops.CreateIndexOp, ops.DropIndexOp)) and op_.table_name in new_tables:
            return False
        return True

    script.upgrade_ops.ops = [op_ for op_ in script.upgrade_ops.ops if keep(op_)]
    if script.downgrade_ops is not None:
        script.downgrade_ops.ops = [op_ for op_ in script.downgrade_ops.ops if keep(op_)]


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        process_revision_directives=process_revision_directives,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            process_revision_directives=process_revision_directives,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
