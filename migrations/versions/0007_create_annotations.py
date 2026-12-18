"""Create variant annotations.

Revision ID: 0007_create_annotations
Revises: 0006_nullable_vcf_alt
Create Date: 2026-12-09
"""

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_create_annotations"
down_revision: str | None = "0006_nullable_vcf_alt"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "annotations",
        sa.Column("annotation_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "variant_id",
            sa.BigInteger(),
            sa.ForeignKey("variants.variant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "annotation_file_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("annotation_files.annotation_file_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("gene", sa.String(), nullable=False),
        sa.Column("clinical_significance", sa.String(), nullable=False),
        sa.UniqueConstraint("variant_id", "annotation_file_id", name="uq_annotations_variant_file"),
    )


def downgrade() -> None:
    op.drop_table("annotations")
