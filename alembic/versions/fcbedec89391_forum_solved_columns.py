"""Add the solved workflow's columns to forums

Revision ID: fcbedec89391
Revises: 7b7243bea62b
Create Date: 2026-12-20

Section 02, item 2. The bot's create_all doesn't add columns to an existing table, so production needs these;
a fresh install already has them, so each step checks first (database/migration_helpers.py).
The new tables (forum_threads, forum_solve_credits) come from create_all, not from here.
"""
from typing import Sequence, Union

import sqlalchemy as sa

from database.migration_helpers import add_column_if_missing, drop_column_if_exists

revision: str = 'fcbedec89391'
down_revision: Union[str, Sequence[str], None] = '7b7243bea62b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    add_column_if_missing('forums', sa.Column('solved_tag_id', sa.BigInteger(), nullable=True))
    add_column_if_missing('forums', sa.Column('lock_on_solve', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    drop_column_if_exists('forums', 'lock_on_solve')
    drop_column_if_exists('forums', 'solved_tag_id')
