"""Add VCF files and variants.

Revision ID: 0002_add_vcf_files_and_variants
Revises: 0001_create_projects
Create Date: 2026-12-03
"""

from typing import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_add_vcf_files_and_variants"
down_revision: str | None = "0001_create_projects"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "vcf_files",
        sa.Column("vcf_file_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("s3_key", sa.String(length=1024), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("variant_count", sa.Integer(), nullable=False),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("vcf_file_id"),
        sa.UniqueConstraint("s3_key"),
    )
    op.create_table(
        "variants",
        sa.Column("variant_id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("vcf_file_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("chrom", sa.String(length=255), nullable=False),
        sa.Column("pos", sa.BigInteger(), nullable=False),
        sa.Column("vcf_id", sa.String(), nullable=True),
        sa.Column("ref", sa.String(), nullable=False),
        sa.Column("alt", sa.String(), nullable=False),
        sa.Column("qual", sa.Float(), nullable=True),
        sa.Column("filter", sa.String(), nullable=False),
        sa.Column("af", sa.Float(), nullable=True),
        sa.Column("info", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(["vcf_file_id"], ["vcf_files.vcf_file_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("variant_id"),
    )
    op.create_index("ix_variants_vcf_file_id", "variants", ["vcf_file_id"])


def downgrade() -> None:
    op.drop_index("ix_variants_vcf_file_id", table_name="variants")
    op.drop_table("variants")
    op.drop_table("vcf_files")
