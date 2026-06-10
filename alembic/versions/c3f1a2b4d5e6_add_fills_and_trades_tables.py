"""add_fills_and_trades_tables

Revision ID: c3f1a2b4d5e6
Revises: 803766211c78
Create Date: 2026-04-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3f1a2b4d5e6'
down_revision: Union[str, Sequence[str], None] = '803766211c78'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add fills and trades tables (Phase A11 — Journal SQLite Migration)."""
    op.create_table(
        'fills',
        sa.Column('id',         sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('fill_id',    sa.String(),  nullable=False),
        sa.Column('date',       sa.String(),  nullable=False),
        sa.Column('timestamp',  sa.DateTime(), nullable=False),
        sa.Column('symbol',     sa.String(),  nullable=False),
        sa.Column('side',       sa.String(),  nullable=False),
        sa.Column('quantity',   sa.Float(),   nullable=False),
        sa.Column('price',      sa.Float(),   nullable=False),
        sa.Column('commission', sa.Float(),   nullable=True),
        sa.Column('fees',       sa.Float(),   nullable=True),
        sa.Column('broker',     sa.String(),  nullable=True),
        sa.Column('account',    sa.String(),  nullable=True),
        sa.Column('order_id',   sa.String(),  nullable=True),
        sa.Column('raw_spread', sa.String(),  nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('fill_id', name='uq_fill_fill_id'),
    )

    op.create_table(
        'trades',
        sa.Column('id',               sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('trade_id',         sa.String(),  nullable=False),
        sa.Column('date',             sa.String(),  nullable=False),
        sa.Column('symbol',           sa.String(),  nullable=False),
        sa.Column('direction',        sa.String(),  nullable=False),
        sa.Column('open_timestamp',   sa.DateTime(), nullable=False),
        sa.Column('close_timestamp',  sa.DateTime(), nullable=False),
        sa.Column('total_quantity',   sa.Float(),   nullable=False),
        sa.Column('avg_entry_price',  sa.Float(),   nullable=False),
        sa.Column('avg_exit_price',   sa.Float(),   nullable=False),
        sa.Column('gross_pnl',        sa.Float(),   nullable=False),
        sa.Column('total_commission', sa.Float(),   nullable=False),
        sa.Column('total_fees',       sa.Float(),   nullable=False),
        sa.Column('net_pnl',          sa.Float(),   nullable=False),
        sa.Column('holding_minutes',  sa.Integer(), nullable=False),
        sa.Column('max_abs_position', sa.Float(),   nullable=False),
        sa.Column('entry_fill_ids',   sa.Text(),    nullable=False),
        sa.Column('exit_fill_ids',    sa.Text(),    nullable=False),
        sa.Column('auction_state',    sa.String(),  nullable=False, server_default=''),
        sa.Column('setup_tag',        sa.String(),  nullable=False, server_default=''),
        sa.Column('trade_allowed',    sa.String(),  nullable=False, server_default=''),
        sa.Column('location_tag',     sa.String(),  nullable=False, server_default=''),
        sa.Column('market_state',     sa.String(),  nullable=False, server_default=''),
        sa.Column('acceptance_type',  sa.String(),  nullable=False, server_default=''),
        sa.Column('setup_quality',    sa.Integer(), nullable=False, server_default='0'),
        sa.Column('vwap_condition',   sa.String(),  nullable=False, server_default=''),
        sa.Column('entry_type',       sa.String(),  nullable=False, server_default=''),
        sa.Column('decision_quality', sa.String(),  nullable=False, server_default=''),
        sa.Column('mae',              sa.Float(),   nullable=True),
        sa.Column('mfe',              sa.Float(),   nullable=True),
        sa.Column('vwap_at_entry',    sa.Float(),   nullable=True),
        sa.Column('execution_quality', sa.String(), nullable=True),
        sa.Column('mistake_tag',      sa.String(),  nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('trade_id', name='uq_trade_trade_id'),
    )


def downgrade() -> None:
    """Drop fills and trades tables."""
    op.drop_table('trades')
    op.drop_table('fills')
