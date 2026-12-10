"""Add users.sid, the student ID number from Canvas, for roster photos.

Revision ID: 0009_sid
Revises: 0008_hidden_offerings
Create Date: 2026-11-17
"""
from alembic import op
import sqlalchemy as sa


revision = "0009_sid"
down_revision = "0008_hidden_offerings"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("sid", sa.String(length=255), nullable=True))


def downgrade():
    with op.batch_alter_table("users") as batch:
        batch.drop_column("sid")
