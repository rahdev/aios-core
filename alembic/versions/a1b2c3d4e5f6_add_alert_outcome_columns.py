"""add_alert_outcome_columns

Revision ID: a1b2c3d4e5f6
Revises: 803766211c78
Create Date: 2026-05-04 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = 'c3f1a2b4d5e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add replay outcome columns to alerts table. Nullable — existing rows unaffected."""
    op.add_column('alerts', sa.Column('replay_outcome', sa.String(), nullable=True))
    op.add_column('alerts', sa.Column('replay_pnl_per_share', sa.Float(), nullable=True))
    op.add_column('alerts', sa.Column('replay_pnl_dollar', sa.Float(), nullable=True))
    op.add_column('alerts', sa.Column('replay_exit_price', sa.Float(), nullable=True))


def downgrade() -> None:
    """Remove replay outcome columns from alerts table."""
    op.drop_column('alerts', 'replay_exit_price')
    op.drop_column('alerts', 'replay_pnl_dollar')
    op.drop_column('alerts', 'replay_pnl_per_share')
    op.drop_column('alerts', 'replay_outcome')
