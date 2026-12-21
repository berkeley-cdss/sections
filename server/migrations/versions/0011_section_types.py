"""Let course admins turn each type of section on or off.

Revision ID: 0011_section_types
Revises: 0010_rejoin_blocks
Create Date: 2026-12-21

Every type is on until a course admin turns it off, so nothing changes for
existing offerings when this deploys.
"""
from alembic import op
import sqlalchemy as sa


revision = "0011_section_types"
down_revision = "0010_rejoin_blocks"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("course_config") as batch:
        for column in ("show_lab", "show_disc", "show_tutoring"):
            batch.add_column(sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    with op.batch_alter_table("course_config") as batch:
        for column in ("show_tutoring", "show_disc", "show_lab"):
            batch.drop_column(column)
