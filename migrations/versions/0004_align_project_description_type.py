"""Align project description type with ORM metadata.

Revision ID: 0004_project_desc_type
Revises: 0003_add_annotation_files
Create Date: 2026-12-03
"""

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_project_desc_type"
down_revision: str | None = "0003_add_annotation_files"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "projects",
        "description",
        existing_type=sa.Text(),
        type_=sa.String(),
        existing_nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "projects",
        "description",
        existing_type=sa.String(),
        type_=sa.Text(),
        existing_nullable=True,
    )
