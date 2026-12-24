"""Forum columns for the nudge ladder (overhaul item 02-7).

forum_threads is made by create_all; its two columns are only added here when the table already exists without them.

Revision ID: a3d1c5e7f902
Revises: fcbedec89391
Create Date: 2026-12-21
"""
from typing import Sequence, Union

import sqlalchemy as sa

from database.migration_helpers import add_column_if_missing, drop_column_if_exists, has_table

revision: str = 'a3d1c5e7f902'
down_revision: Union[str, Sequence[str], None] = 'fcbedec89391'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DAYS = {'nudge_ask_days' : '3', 'nudge_stale_days' : '4', 'nudge_close_days' : '7'}


def upgrade() -> None:
    add_column_if_missing('forums', sa.Column('stale_tag_id', sa.BigInteger(), nullable=True))
    add_column_if_missing('forums', sa.Column('nudge_enabled', sa.Boolean(), nullable=False, server_default=sa.false()))
    for name, default in DAYS.items() :
        add_column_if_missing('forums', sa.Column(name, sa.BigInteger(), nullable=False, server_default=default))
    if has_table('forum_threads') :
        for name in ('closed_at', 'nudged_at') :
            add_column_if_missing('forum_threads', sa.Column(name, sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for name in ('nudged_at', 'closed_at') :
        drop_column_if_exists('forum_threads', name)
    for name in (*reversed(DAYS), 'nudge_enabled', 'stale_tag_id') :
        drop_column_if_exists('forums', name)
