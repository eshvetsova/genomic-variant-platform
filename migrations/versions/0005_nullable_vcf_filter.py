"""Allow missing VCF FILTER values.

Revision ID: 0005_nullable_vcf_filter
Revises: 0004_project_desc_type
Create Date: 2026-12-09
"""

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_nullable_vcf_filter"
down_revision: str | None = "0004_project_desc_type"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "variants",
        "filter",
        existing_type=sa.String(),
        nullable=True,
    )


def downgrade() -> None:
    op.execute("UPDATE variants SET filter = '.' WHERE filter IS NULL")
    op.alter_column(
        "variants",
        "filter",
        existing_type=sa.String(),
        nullable=False,
    )
