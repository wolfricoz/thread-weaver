"""Ticket transcripts: the key each one was encrypted with, marks, deleted images, reminders and the list of what expires.

The new tables come from create_all. Transcripts were never switched on before this, so there are no rows without a key.

Revision ID: b91e6d3a47f5
Revises: e4f7a92c3b18
Create Date: 2026-12-25
"""
from typing import Sequence, Union

import sqlalchemy as sa

from database.migration_helpers import add_column_if_missing, drop_column_if_exists, has_table

revision: str = 'b91e6d3a47f5'
down_revision: Union[str, Sequence[str], None] = 'e4f7a92c3b18'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = 'ticket_transcripts'


def _columns() -> list[sa.Column]:
    return [
        # A row with an empty name can't be read, but can be deleted (classes/tickets/TranscriptCrypto.py).
        sa.Column('key_id', sa.String(16), nullable=False, server_default=''),
        sa.Column('without_images', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('reminded_days', sa.Integer(), nullable=True),
        sa.Column('marked_days', sa.Integer(), nullable=True),
        sa.Column('mark_reason', sa.Text(), nullable=True),
        sa.Column('marked_by', sa.BigInteger(), nullable=True),
        sa.Column('marked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('listed_expiry', sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    if not has_table(TABLE):  # create_all makes it, with the columns, when the bot starts
        return
    for column in _columns():
        add_column_if_missing(TABLE, column)


def downgrade() -> None:
    for column in reversed(_columns()):
        drop_column_if_exists(TABLE, column.name)
