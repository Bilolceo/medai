"""a receipt remembers its Telegram cards

A payment receipt is settled either on the dashboard or under its photo in
the doctor's Telegram bot, and both have to say what happened. The photo now
keeps who settled it and which Telegram messages show it, so those messages
can be updated whichever side was first.

Revision ID: b2f7d4c81e96
Revises: e6b1c3d9a4f2
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b2f7d4c81e96"
down_revision: str | Sequence[str] | None = "e6b1c3d9a4f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("patient_media", sa.Column("settled_by", sa.Text(), nullable=True))
    op.add_column("patient_media", sa.Column("telegram", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("patient_media", "telegram")
    op.drop_column("patient_media", "settled_by")
