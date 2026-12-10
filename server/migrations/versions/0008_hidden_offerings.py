"""Add offerings.hidden, so hiding an offering keeps its row instead of
deleting it (#101).

Revision ID: 0008_hidden_offerings
Revises: 0007_canvas_tokens
Create Date: 2026-12-04

Deleting the row lost the link between a Canvas course and its key, so an
offering linked from the monorepo (key "cs61a", ...) came back empty when
imported again. Offerings deleted before this aren't restored here.
"""
from alembic import op
import sqlalchemy as sa


revision = "0008_hidden_offerings"
down_revision = "0007_canvas_tokens"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("offerings") as batch:
        batch.add_column(sa.Column("hidden", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    with op.batch_alter_table("offerings") as batch:
        batch.drop_column("hidden")
