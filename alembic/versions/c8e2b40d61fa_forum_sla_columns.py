"""Forum columns for the reply-time alerts (overhaul item 02-9).

Revision ID: c8e2b40d61fa
Revises: a3d1c5e7f902
Create Date: 2026-12-21
"""
from typing import Sequence, Union

import sqlalchemy as sa

from database.migration_helpers import add_column_if_missing, drop_column_if_exists

revision: str = 'c8e2b40d61fa'
down_revision: Union[str, Sequence[str], None] = 'a3d1c5e7f902'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    add_column_if_missing('forums', sa.Column('sla_hours', sa.BigInteger(), nullable=True))
    add_column_if_missing('forums', sa.Column('sla_since', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    drop_column_if_exists('forums', 'sla_since')
    drop_column_if_exists('forums', 'sla_hours')
