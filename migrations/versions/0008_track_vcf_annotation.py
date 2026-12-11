"""Track successful VCF annotation runs.

Revision ID: 0008_track_vcf_annotation
Revises: 0007_create_annotations
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_track_vcf_annotation"
down_revision = "0007_create_annotations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "vcf_files",
        sa.Column("annotation_completed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute(
        """
        UPDATE vcf_files
        SET annotation_completed = true
        WHERE EXISTS (
            SELECT 1
            FROM variants
            JOIN annotations ON annotations.variant_id = variants.variant_id
            WHERE variants.vcf_file_id = vcf_files.vcf_file_id
        )
        """
    )


def downgrade() -> None:
    op.drop_column("vcf_files", "annotation_completed")
