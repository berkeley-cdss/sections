"""Keep students staff remove from a section from joining that type again
on their own for a while.

Revision ID: 0010_rejoin_blocks
Revises: 0009_sid
Create Date: 2026-12-16

Off for every type until a course admin turns it on, so nothing changes for
existing offerings when this deploys.
"""
from alembic import op
import sqlalchemy as sa


revision = "0010_rejoin_blocks"
down_revision = "0009_sid"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("course_config") as batch:
        for column in ("block_rejoin_lab", "block_rejoin_disc", "block_rejoin_tutoring"):
            batch.add_column(sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("rejoin_block_hours", sa.Integer(), nullable=False, server_default="48"))

    op.create_table(
        "rejoin_blocks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("course", sa.String(length=255), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("section_type", sa.String(length=255), nullable=False),
        sa.Column("until", sa.Integer(), nullable=False),
    )
    op.create_index("ix_rejoin_blocks_user_id", "rejoin_blocks", ["user_id"])
    op.create_index("ix_rejoin_blocks_until", "rejoin_blocks", ["until"])


def downgrade():
    op.drop_index("ix_rejoin_blocks_until", table_name="rejoin_blocks")
    op.drop_index("ix_rejoin_blocks_user_id", table_name="rejoin_blocks")
    op.drop_table("rejoin_blocks")
    with op.batch_alter_table("course_config") as batch:
        for column in ("rejoin_block_hours", "block_rejoin_tutoring", "block_rejoin_disc", "block_rejoin_lab"):
            batch.drop_column(column)
