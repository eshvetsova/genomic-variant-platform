"""Store reference assemblies and preserve distinct ClinVar classifications."""

import sqlalchemy as sa
from alembic import op

revision = "0009_assembly_aware_annotations"
down_revision = "0008_track_vcf_annotation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("vcf_files", "annotation_files", "annotations"):
        op.add_column(table, sa.Column("assembly", sa.String(16), nullable=True))
    op.drop_constraint("uq_annotations_variant_file", "annotations", type_="unique")
    op.create_unique_constraint(
        "uq_annotations_classification",
        "annotations",
        ["variant_id", "annotation_file_id", "gene", "clinical_significance"],
    )
    op.execute("UPDATE vcf_files SET annotation_completed = false WHERE annotation_completed")


def downgrade() -> None:
    op.drop_constraint("uq_annotations_classification", "annotations", type_="unique")
    op.execute(
        """
        DELETE FROM annotations AS duplicate
        USING annotations AS retained
        WHERE duplicate.variant_id = retained.variant_id
          AND duplicate.annotation_file_id = retained.annotation_file_id
          AND duplicate.annotation_id > retained.annotation_id
        """
    )
    op.create_unique_constraint(
        "uq_annotations_variant_file", "annotations", ["variant_id", "annotation_file_id"]
    )
    for table in ("annotations", "annotation_files", "vcf_files"):
        op.drop_column(table, "assembly")
