"""Record the source of each ClinVar match coordinate."""

import sqlalchemy as sa
from alembic import op

revision = "0010_annotation_coordinate"
down_revision = "0009_assembly_aware_annotations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("annotations", sa.Column("coordinate_source", sa.String(16), nullable=True))
    op.create_check_constraint(
        "ck_annotations_coordinate_source",
        "annotations",
        "coordinate_source IN ('position_vcf', 'start')",
    )
    op.execute(
        "UPDATE annotations SET coordinate_source = 'position_vcf' WHERE assembly IS NOT NULL"
    )


def downgrade() -> None:
    # The previous application version cannot identify or reproduce Start-based matches.
    op.execute(
        """
        UPDATE vcf_files
        SET annotation_completed = false
        WHERE EXISTS (
            SELECT 1
            FROM variants
            JOIN annotations ON annotations.variant_id = variants.variant_id
            WHERE variants.vcf_file_id = vcf_files.vcf_file_id
              AND annotations.coordinate_source = 'start'
        )
        """
    )
    op.execute("UPDATE annotations SET assembly = NULL WHERE coordinate_source = 'start'")
    op.drop_constraint("ck_annotations_coordinate_source", "annotations", type_="check")
    op.drop_column("annotations", "coordinate_source")
