"""Schema checks for Alembic migrations.

The bot runs ``Base.metadata.create_all`` at startup (``main.py``), so by the time a migration runs, every table in
``database/database.py`` already exists, often with the new columns and constraints too: a fresh install gets them
from ``create_all``, and production has had most tables for a long time. A migration must therefore never create a
table, and must never assume the schema is in its "before" state. Each step checks the live schema first and only
changes what is actually missing or different, so the same migration works on a fresh database, on production and
when it is run a second time.

Use these helpers from ``upgrade()`` and ``downgrade()`` instead of the bare ``op.*`` calls autogenerate writes.
"""
from typing import Iterable, Optional

import sqlalchemy as sa
from alembic import op


def _inspector() -> sa.engine.reflection.Inspector :
	# A fresh inspector per call: reflection is cached on the inspector, and earlier steps may have changed the schema.
	return sa.inspect(op.get_bind())


def has_table(table: str) -> bool :
	return _inspector().has_table(table)


def has_column(table: str, column: str) -> bool :
	if not has_table(table) :
		return False
	return any(col["name"] == column for col in _inspector().get_columns(table))


def has_index(table: str, name: str) -> bool :
	"""True for a plain index. Postgres also reports the index behind a unique constraint here, marked with
	``duplicates_constraint``; that one can only go with drop_constraint, so it does not count."""
	if not has_table(table) :
		return False
	return any(
		index["name"] == name and not index.get("duplicates_constraint")
		for index in _inspector().get_indexes(table)
	)


def find_unique_constraint(table: str, columns: Iterable[str]) -> Optional[str] :
	"""Name of the unique constraint on exactly these columns, or None. Matches on columns, not name, so a
	constraint that create_all named differently still counts."""
	if not has_table(table) :
		return None
	wanted = set(columns)
	for constraint in _inspector().get_unique_constraints(table) :
		if set(constraint["column_names"]) == wanted :
			return constraint["name"]
	return None


def has_unique_constraint_named(table: str, name: str) -> bool :
	if not has_table(table) :
		return False
	return any(constraint["name"] == name for constraint in _inspector().get_unique_constraints(table))


def find_foreign_keys(table: str, columns: Iterable[str], referred_table: str) -> list[dict] :
	"""Every foreign key from these columns of ``table`` to ``referred_table``, as reflected."""
	if not has_table(table) :
		return []
	wanted = list(columns)
	return [
		fk for fk in _inspector().get_foreign_keys(table)
		if fk["constrained_columns"] == wanted and fk["referred_table"] == referred_table
	]


def add_column_if_missing(table: str, column: sa.Column) -> None :
	if has_column(table, column.name) :
		print(f"Skipping add_column {table}.{column.name}: it already exists")
		return
	op.add_column(table, column)


def drop_column_if_exists(table: str, column: str) -> None :
	if not has_column(table, column) :
		print(f"Skipping drop_column {table}.{column}: it does not exist")
		return
	op.drop_column(table, column)


def drop_index_if_exists(table: str, name: str) -> None :
	if not has_index(table, name) :
		print(f"Skipping drop_index {name}: it does not exist")
		return
	op.drop_index(name, table_name=table)


def create_index_if_missing(table: str, name: str, columns: list[str], unique: bool = False) -> None :
	if has_index(table, name) :
		print(f"Skipping create_index {name}: it already exists")
		return
	op.create_index(name, table, columns, unique=unique)


def create_unique_constraint_if_missing(table: str, name: str, columns: list[str]) -> None :
	existing = find_unique_constraint(table, columns)
	if existing is not None :
		print(f"Skipping create_unique_constraint {name}: {existing} already covers {columns}")
		return
	op.create_unique_constraint(name, table, columns)


def drop_constraint_if_exists(table: str, name: str, type_: str) -> None :
	inspector = _inspector()
	if not inspector.has_table(table) :
		print(f"Skipping drop_constraint {name}: table {table} does not exist")
		return
	if type_ == "unique" :
		names = [c["name"] for c in inspector.get_unique_constraints(table)]
	elif type_ == "foreignkey" :
		names = [c["name"] for c in inspector.get_foreign_keys(table)]
	elif type_ == "check" :
		names = [c["name"] for c in inspector.get_check_constraints(table)]
	elif type_ == "primary" :
		names = [inspector.get_pk_constraint(table).get("name")]
	else :
		raise ValueError(f"Unknown constraint type: {type_}")
	if name not in names :
		print(f"Skipping drop_constraint {name}: it does not exist")
		return
	op.drop_constraint(name, table, type_=type_)
