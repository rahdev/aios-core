"""add trade_plans table

Revision ID: d4e5f6a7b8c9
Revises: b2c3d4e5f6a7
Create Date: 2026-05-07 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, Sequence[str], None] = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trade_plans",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("date", sa.String(), nullable=False),
        sa.Column("symbol", sa.String(), nullable=False),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("market_state", sa.String(), nullable=False),
        sa.Column("market_state_detail", sa.Text(), nullable=False),
        sa.Column("prior_week_context_shift", sa.Text(), nullable=False),
        sa.Column("setups_json", sa.Text(), nullable=False),
        sa.Column("opening_scenarios_json", sa.Text(), nullable=False),
        sa.Column("no_trade_zone_low", sa.Float(), nullable=True),
        sa.Column("no_trade_zone_high", sa.Float(), nullable=True),
        sa.Column("no_trade_reason", sa.Text(), nullable=True),
        sa.Column("key_shift", sa.Text(), nullable=True),
        sa.Column("raw_claude_response", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("trade_plans")
