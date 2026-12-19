"""Add reminder to forums table

Revision ID: 7b7243bea62b
Revises:
Create Date: 2026-05-11 22:00:07.107178

The bot's create_all has usually made forums.reminder and the new forum_cleanup constraints already, so every step
checks the live schema first (see database/migration_helpers.py) and only alters what is still in the old state.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from database.migration_helpers import (
    add_column_if_missing,
    create_index_if_missing,
    create_unique_constraint_if_missing,
    drop_column_if_exists,
    drop_constraint_if_exists,
    drop_index_if_exists,
    find_foreign_keys,
)


# revision identifiers, used by Alembic.
revision: str = '7b7243bea62b'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FK_NAME = 'forum_cleanup_forum_id_fkey'
OLD_UNIQUE_NAME = 'forum_cleanup_forum_id_key'
NEW_UNIQUE_NAME = 'forum_cleanup_forum_id_key_unique'


def _set_cleanup_foreign_key(onupdate: Union[str, None]) -> None:
    """Make forum_cleanup.forum_id -> forums.id cascade on delete, with the given onupdate, replacing any FK that
    differs. Leaves a matching FK alone."""
    existing = find_foreign_keys('forum_cleanup', ['forum_id'], 'forums')
    for fk in existing:
        options = fk.get('options', {})
        if (options.get('ondelete') or '').upper() == 'CASCADE' and (options.get('onupdate') or None) == onupdate:
            print(f"Skipping foreign key change: {fk['name']} already matches")
            return
    for fk in existing:
        op.drop_constraint(fk['name'], 'forum_cleanup', type_='foreignkey')
    op.create_foreign_key(FK_NAME, 'forum_cleanup', 'forums', ['forum_id'], ['id'], ondelete='CASCADE',
                          onupdate=onupdate)


def upgrade() -> None:
    # The old (forum_id, key) uniqueness went by another name; it may be a plain index or a constraint.
    drop_index_if_exists('forum_cleanup', OLD_UNIQUE_NAME)
    drop_constraint_if_exists('forum_cleanup', OLD_UNIQUE_NAME, type_='unique')
    create_unique_constraint_if_missing('forum_cleanup', NEW_UNIQUE_NAME, ['forum_id', 'key'])

    # The old foreign key also cascaded on update; the model now only cascades on delete.
    _set_cleanup_foreign_key(onupdate=None)

    add_column_if_missing('forums', sa.Column('reminder', sa.String(length=2000), nullable=True))


def downgrade() -> None:
    drop_column_if_exists('forums', 'reminder')
    _set_cleanup_foreign_key(onupdate='CASCADE')
    drop_constraint_if_exists('forum_cleanup', NEW_UNIQUE_NAME, type_='unique')
    create_index_if_missing('forum_cleanup', OLD_UNIQUE_NAME, ['forum_id', 'key'], unique=True)
