from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.schema import CreateSchema

from app.models.annotation import AnnotationFile, VariantAnnotation
from app.models.project import Project
from app.models.vcf import Variant, VcfFile

ANNOTATIONS_REVISION = "0007_create_annotations"
STATUS_REVISION = "0008_track_vcf_annotation"
ASSEMBLY_REVISION = "0009_assembly_aware_annotations"
COORDINATE_REVISION = "0010_annotation_coordinate"
NULLABLE_METADATA_REVISION = "0011_nullable_clinvar_metadata"


@pytest.mark.integration
@pytest.mark.anyio
async def test_annotation_migrations_backfill_existing_matches_and_downgrade(postgres_engine):
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    scripts = ScriptDirectory.from_config(config)
    prior_revisions = list(scripts.walk_revisions(head=ANNOTATIONS_REVISION))
    status = scripts.get_revision(STATUS_REVISION)
    assembly = scripts.get_revision(ASSEMBLY_REVISION)
    coordinate = scripts.get_revision(COORDINATE_REVISION)
    nullable_metadata = scripts.get_revision(NULLABLE_METADATA_REVISION)
    annotations = scripts.get_revision(ANNOTATIONS_REVISION)
    schema = f"test_analysis_{uuid4().hex}"

    def migrate(connection, revisions, direction):
        with Operations.context(MigrationContext.configure(connection)):
            for revision in revisions:
                getattr(revision.module, direction)()

    # The connection rolls back the temporary schema and its data when the test ends.
    async with postgres_engine.connect() as connection:
        await connection.execute(CreateSchema(schema))
        await connection.execute(text(f"SET LOCAL search_path TO {schema}"))
        await connection.run_sync(migrate, reversed(prior_revisions), "upgrade")

        project_id = uuid4()
        matched, unmatched, new_file = (uuid4() for _ in range(3))
        annotation_file_id = uuid4()
        await connection.execute(
            Project.__table__.insert(),
            {"project_id": project_id, "name": "Legacy cohort", "lead_scientist": "Test"},
        )

        def vcf(file_id):
            return {
                "vcf_file_id": file_id,
                "project_id": project_id,
                "filename": "sample.vcf",
                "s3_key": f"vcf/{file_id}",
                "sample_count": 0,
                "variant_count": 1,
            }

        await connection.execute(VcfFile.__table__.insert(), [vcf(matched), vcf(unmatched)])
        await connection.execute(
            AnnotationFile.__table__.insert(),
            {
                "annotation_file_id": annotation_file_id,
                "project_id": project_id,
                "filename": "clinvar.tsv",
                "s3_key": "annotation/clinvar",
                "column_format": "simplified",
                "entry_count": 1,
            },
        )
        variant_id = await connection.scalar(
            Variant.__table__.insert().returning(Variant.variant_id),
            {"vcf_file_id": matched, "chrom": "1", "pos": 100, "ref": "A", "alt": "C", "info": {}},
        )
        await connection.execute(
            VariantAnnotation.__table__.insert(),
            {
                "variant_id": variant_id,
                "annotation_file_id": annotation_file_id,
                "gene": "GENE1",
                "clinical_significance": "Pathogenic",
            },
        )

        await connection.run_sync(migrate, (status,), "upgrade")
        await connection.execute(VcfFile.__table__.insert(), vcf(new_file))
        flags = await connection.execute(select(VcfFile.vcf_file_id, VcfFile.annotation_completed))
        assert dict(flags.all()) == {matched: True, unmatched: False, new_file: False}

        await connection.run_sync(migrate, (assembly,), "upgrade")
        flags = await connection.execute(select(VcfFile.vcf_file_id, VcfFile.annotation_completed))
        assert dict(flags.all()) == {matched: False, unmatched: False, new_file: False}
        assert (await connection.execute(select(VariantAnnotation.assembly))).all() == [(None,)]
        await connection.execute(
            VariantAnnotation.__table__.insert(),
            {
                "variant_id": variant_id,
                "annotation_file_id": annotation_file_id,
                "gene": "GENE1",
                "clinical_significance": "Benign",
                "assembly": "GRCh38",
            },
        )
        await connection.run_sync(migrate, (coordinate,), "upgrade")
        provenance = await connection.execute(
            select(VariantAnnotation.clinical_significance, VariantAnnotation.coordinate_source)
        )
        assert dict(provenance.all()) == {"Pathogenic": None, "Benign": "position_vcf"}
        await connection.execute(
            VariantAnnotation.__table__.insert(),
            {
                "variant_id": variant_id,
                "annotation_file_id": annotation_file_id,
                "gene": "GENE1",
                "clinical_significance": "Likely_pathogenic",
                "assembly": "GRCh38",
                "coordinate_source": "start",
            },
        )
        await connection.execute(
            update(VcfFile).where(VcfFile.vcf_file_id == matched).values(annotation_completed=True)
        )
        await connection.run_sync(migrate, (nullable_metadata,), "upgrade")
        incomplete_match = {
            "variant_id": variant_id,
            "annotation_file_id": annotation_file_id,
            "gene": None,
            "clinical_significance": None,
            "assembly": "GRCh38",
            "coordinate_source": "position_vcf",
        }
        statement = (
            insert(VariantAnnotation)
            .values([incomplete_match, incomplete_match])
            .on_conflict_do_nothing(constraint="uq_annotations_classification")
            .returning(VariantAnnotation.annotation_id)
        )
        annotation_id = (await connection.scalars(statement)).one()
        await connection.execute(
            VariantAnnotation.__table__.delete().where(
                VariantAnnotation.annotation_id == annotation_id
            )
        )
        await connection.run_sync(migrate, (nullable_metadata,), "downgrade")
        await connection.run_sync(migrate, (coordinate,), "downgrade")
        provenance = await connection.execute(
            select(VariantAnnotation.clinical_significance, VariantAnnotation.assembly)
        )
        assert dict(provenance.all()) == {
            "Pathogenic": None,
            "Benign": "GRCh38",
            "Likely_pathogenic": None,
        }
        complete = await connection.scalar(
            select(VcfFile.annotation_completed).where(VcfFile.vcf_file_id == matched)
        )
        assert complete is False
        await connection.run_sync(migrate, (assembly,), "downgrade")
        assert (
            await connection.execute(select(VariantAnnotation.clinical_significance))
        ).scalars().all() == ["Pathogenic"]

        await connection.run_sync(migrate, (status,), "downgrade")
        columns = await connection.run_sync(
            lambda conn: inspect(conn).get_columns("vcf_files", schema=schema)
        )
        assert "annotation_completed" not in {column["name"] for column in columns}
        assert await connection.scalar(select(VariantAnnotation.gene)) == "GENE1"

        await connection.run_sync(migrate, (annotations,), "downgrade")
        assert not await connection.run_sync(
            lambda conn: inspect(conn).has_table("annotations", schema=schema)
        )
