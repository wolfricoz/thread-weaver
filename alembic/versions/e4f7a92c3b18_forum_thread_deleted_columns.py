"""When a forum post was deleted, and when the bot last looked whether it still exists.

Revision ID: e4f7a92c3b18
Revises: c8e2b40d61fa
Create Date: 2026-12-25
"""
from typing import Sequence, Union

import sqlalchemy as sa

from database.migration_helpers import add_column_if_missing, drop_column_if_exists, has_table

revision: str = 'e4f7a92c3b18'
down_revision: Union[str, Sequence[str], None] = 'c8e2b40d61fa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = ('deleted_at', 'checked_at')


def upgrade() -> None:
    if not has_table('forum_threads'):  # create_all makes it, with the columns, when the bot starts
        return
    for name in COLUMNS:
        add_column_if_missing('forum_threads', sa.Column(name, sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for name in reversed(COLUMNS):
        drop_column_if_exists('forum_threads', name)
