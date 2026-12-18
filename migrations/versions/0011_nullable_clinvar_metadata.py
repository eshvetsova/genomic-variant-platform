"""Allow ClinVar matches with missing gene or classification metadata."""

from alembic import op

revision = "0011_nullable_clinvar_metadata"
down_revision = "0010_annotation_coordinate"
branch_labels = None
depends_on = None

COLUMNS = ["variant_id", "annotation_file_id", "gene", "clinical_significance"]
CONSTRAINT = "uq_annotations_classification"


def upgrade() -> None:
    for column in COLUMNS[2:]:
        op.alter_column("annotations", column, nullable=True)
    op.drop_constraint(CONSTRAINT, "annotations", type_="unique")
    op.create_unique_constraint(
        CONSTRAINT, "annotations", COLUMNS, postgresql_nulls_not_distinct=True
    )


def downgrade() -> None:
    # PostgreSQL rejects this downgrade if missing metadata has already been stored.
    for column in COLUMNS[2:]:
        op.alter_column("annotations", column, nullable=False)
    op.drop_constraint(CONSTRAINT, "annotations", type_="unique")
    op.create_unique_constraint(CONSTRAINT, "annotations", COLUMNS)
