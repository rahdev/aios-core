"""add_levels_tables

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-05-04 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b2c3d4e5f6a7'
down_revision: Union[str, Sequence[str], None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create levels and market_state_signals tables (WF31 — Level Detection Engine)."""
    op.create_table(
        'levels',
        sa.Column('id',                 sa.Integer(),  nullable=False),
        sa.Column('date',               sa.String(),   nullable=False),
        sa.Column('symbol',             sa.String(),   nullable=False),
        sa.Column('price_centroid',     sa.Float(),    nullable=False),
        sa.Column('zone_low',           sa.Float(),    nullable=False),
        sa.Column('zone_high',          sa.Float(),    nullable=False),
        sa.Column('level_type',         sa.String(),   nullable=False),
        sa.Column('touch_count',        sa.Integer(),  nullable=False),
        sa.Column('significance_score', sa.Float(),    nullable=False),
        sa.Column('setup_types',        sa.String(),   nullable=True),
        sa.Column('is_tradeable',       sa.Boolean(),  nullable=False),
        sa.Column('premarket_status',   sa.String(),   nullable=True),
        sa.Column('mode',               sa.String(),   nullable=False),
        sa.Column('created_at',         sa.DateTime(), nullable=False),
        sa.Column('updated_at',         sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'market_state_signals',
        sa.Column('id',                       sa.Integer(),  nullable=False),
        sa.Column('date',                     sa.String(),   nullable=False),
        sa.Column('symbol',                   sa.String(),   nullable=False),
        sa.Column('mode',                     sa.String(),   nullable=False),
        sa.Column('atr_expansion_ratio',      sa.Float(),    nullable=True),
        sa.Column('vwap_distance_pct',        sa.Float(),    nullable=True),
        sa.Column('above_below_vwap',         sa.String(),   nullable=True),
        sa.Column('prior_day_range_pct',      sa.Float(),    nullable=True),
        sa.Column('prior_week_high',          sa.Float(),    nullable=True),
        sa.Column('prior_week_low',           sa.Float(),    nullable=True),
        sa.Column('prior_week_avg_range_pct', sa.Float(),    nullable=True),
        sa.Column('premarket_flush_level',    sa.Float(),    nullable=True),
        sa.Column('premarket_reclaim_level',  sa.Float(),    nullable=True),
        sa.Column('premarket_direction',      sa.String(),   nullable=True),
        sa.Column('premarket_trap_detected',  sa.Boolean(),  nullable=True),
        sa.Column('created_at',               sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    """Drop levels and market_state_signals tables."""
    op.drop_table('market_state_signals')
    op.drop_table('levels')
