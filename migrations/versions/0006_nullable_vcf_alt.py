"""Allow reference-only VCF variant rows.

Revision ID: 0006_nullable_vcf_alt
Revises: 0005_nullable_vcf_filter
Create Date: 2026-12-09
"""

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_nullable_vcf_alt"
down_revision: str | None = "0005_nullable_vcf_filter"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.alter_column("variants", "alt", existing_type=sa.String(), nullable=True)


def downgrade() -> None:
    op.execute("UPDATE variants SET alt = '.' WHERE alt IS NULL")
    op.alter_column("variants", "alt", existing_type=sa.String(), nullable=False)
