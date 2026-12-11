import asyncio
import sqlite3
import tempfile
from pathlib import Path
from uuid import UUID

from app.domain.analysis import CoordinateSource, HighRiskVariantQuery, VariantQuery, VcfSummary
from app.domain.assembly import resolve_assembly, validate_assembly
from app.domain.errors import InvalidInputError, NotFoundError
from app.infrastructure.file_storage import FileStorage, StoredObjectNotFoundError
from app.models.vcf import VcfFile
from app.parsers.clinvar import (
    ClinVarReadStats,
    IncompatibleClinVarFile,
    iter_clinvar_records,
    normalize_chromosome,
)
from app.parsers.vcf import DEFAULT_MAX_UPLOAD_BYTES, read_vcf_assembly
from app.repositories.analysis import AnalysisRepository, AnnotatedVariant

START_FALLBACK_WARNING = (
    "PositionVCF was not found. Using Start for single-base substitutions only."
)


def _build_index(
    path: Path, db_path: Path, compressed: bool, assembly: str, file_assembly: str | None
) -> tuple[bool, ClinVarReadStats]:
    index = sqlite3.connect(db_path)
    stats = ClinVarReadStats()
    try:
        index.execute(
            "CREATE TABLE clinvar (chrom TEXT, pos INTEGER, ref TEXT, alt TEXT, gene TEXT, "
            "significance TEXT, PRIMARY KEY (chrom, pos, ref, alt, gene, significance))"
        )
        batch = []
        for item in iter_clinvar_records(
            path,
            compressed=compressed,
            file_assembly=file_assembly,
            target_assembly=assembly,
            stats=stats,
        ):
            batch.append(
                (item.chrom, item.pos, item.ref, item.alt, item.gene, item.clinical_significance)
            )
            if len(batch) >= 2000:
                index.executemany("INSERT OR IGNORE INTO clinvar VALUES (?, ?, ?, ?, ?, ?)", batch)
                batch.clear()
        if batch:
            index.executemany("INSERT OR IGNORE INTO clinvar VALUES (?, ?, ?, ?, ?, ?)", batch)
        index.commit()
        has_records = bool(index.execute("SELECT EXISTS (SELECT 1 FROM clinvar)").fetchone()[0])
        return has_records, stats
    finally:
        index.close()


class AnalysisService:
    def __init__(
        self,
        repository: AnalysisRepository,
        storage: FileStorage,
        max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    ):
        self.repository = repository
        self.storage = storage
        self.max_upload_bytes = max_upload_bytes

    async def query_variants(
        self, vcf_id: UUID, filters: VariantQuery
    ) -> tuple[list[AnnotatedVariant], bool]:
        vcf = await self._require_vcf(vcf_id)
        if not vcf.annotation_completed and (
            filters.gene is not None or filters.significance is not None
        ):
            return [], True
        return await self.repository.query_variants(vcf_id, filters), False

    async def list_high_risk_variants(
        self, vcf_file_id: UUID, filters: HighRiskVariantQuery
    ) -> tuple[list[AnnotatedVariant], bool]:
        vcf = await self._require_vcf(vcf_file_id)
        if not vcf.annotation_completed:
            return [], True
        return await self.repository.list_high_risk_variants(vcf_file_id, filters), False

    async def summarize(self, vcf_file_id: UUID) -> tuple[VcfSummary, bool]:
        result = await self.repository.summarize(vcf_file_id)
        if result is None:
            raise NotFoundError(f"VCF file {vcf_file_id} was not found")
        return result.summary, not result.annotation_completed

    async def _require_vcf(self, vcf_file_id: UUID) -> VcfFile:
        vcf = await self.repository.get_vcf(vcf_file_id)
        if vcf is None:
            raise NotFoundError(f"VCF file {vcf_file_id} was not found")
        return vcf

    async def annotate(
        self,
        vcf_id: UUID,
        assembly: str | None = None,
        annotation_file_ids: list[UUID] | None = None,
    ) -> dict:
        explicit_assembly = validate_assembly(assembly)
        vcf = await self.repository.get_vcf_for_update(vcf_id)
        if vcf is None:
            raise NotFoundError(f"VCF file {vcf_id} was not found")
        annotation_files = await self.repository.list_annotation_files(vcf.project_id)
        if annotation_file_ids is not None:
            requested = set(annotation_file_ids)
            if requested - {source.annotation_file_id for source in annotation_files}:
                raise NotFoundError(
                    "One or more selected ClinVar files were not found in this project"
                )
            annotation_files = [
                source for source in annotation_files if source.annotation_file_id in requested
            ]

        matched_count = 0
        skipped_files: dict[UUID, str] = {}
        warnings: dict[UUID, dict[str, str | int]] = {}
        with tempfile.TemporaryDirectory(prefix="genomic-annotation-") as directory:
            base = Path(directory)
            declared_assembly = vcf.assembly
            if declared_assembly is None:
                vcf_path = base / "original.vcf"
                try:
                    await self.storage.download_file(vcf.s3_key, vcf_path)
                except StoredObjectNotFoundError as exc:
                    raise NotFoundError(
                        f"The original upload for VCF file {vcf_id} is missing from storage. "
                        "Re-upload the VCF and annotate using the new file ID."
                    ) from exc
                declared_assembly = await asyncio.to_thread(
                    read_vcf_assembly,
                    vcf_path,
                    compressed=vcf.filename.lower().endswith(".gz"),
                    max_bytes=self.max_upload_bytes,
                )
                vcf_path.unlink()
            resolved_assembly = resolve_assembly(declared_assembly, explicit_assembly)
            if resolved_assembly is None:
                raise InvalidInputError(
                    "VCF reference assembly is unknown. Supply the assembly query parameter."
                )
            if not annotation_files:
                raise InvalidInputError(
                    f"Upload ClinVar records for {resolved_assembly} to this project."
                )

            for annotation_file in annotation_files:
                source_id = annotation_file.annotation_file_id
                with tempfile.TemporaryDirectory(dir=base) as source_directory:
                    path = Path(source_directory) / "clinvar.tsv"
                    database_path = Path(source_directory) / "clinvar.db"
                    try:
                        await self.storage.download_file(annotation_file.s3_key, path)
                    except StoredObjectNotFoundError:
                        skipped_files[source_id] = (
                            "The ClinVar upload is missing from storage. Re-upload the file."
                        )
                        continue
                    compressed = annotation_file.filename.lower().endswith(".gz")
                    try:
                        compatible, stats = await asyncio.to_thread(
                            _build_index,
                            path,
                            database_path,
                            compressed,
                            resolved_assembly,
                            annotation_file.assembly,
                        )
                    except IncompatibleClinVarFile as exc:
                        skipped_files[source_id] = str(exc)
                        continue
                    if not compatible:
                        reason = f"No usable records for {resolved_assembly}"
                        if stats.coordinate_source == CoordinateSource.START:
                            reason += (
                                f". {START_FALLBACK_WARNING} "
                                f"Skipped non-SNV rows: {stats.skipped_non_snv_rows}"
                            )
                        skipped_files[source_id] = reason
                        continue
                    if stats.coordinate_source == CoordinateSource.START:
                        warnings[source_id] = {
                            "message": START_FALLBACK_WARNING,
                            "skipped_non_snv_rows": stats.skipped_non_snv_rows,
                        }
                    matched_count += await self._annotate_file(
                        vcf_id, source_id, resolved_assembly, stats.coordinate_source, database_path
                    )

        if len(skipped_files) == len(annotation_files):
            reasons = ", ".join(
                f"{file_id} ({reason})" for file_id, reason in skipped_files.items()
            )
            raise InvalidInputError(
                f"No usable ClinVar records for {resolved_assembly}. "
                f"Upload or select compatible files. Skipped files: {reasons}"
            )
        vcf.assembly = resolved_assembly
        await self.repository.complete_annotation(vcf)
        return {
            "vcf_id": vcf_id,
            "matched_count": matched_count,
            "skipped_files": skipped_files,
            "warnings": warnings,
        }

    async def _annotate_file(
        self,
        vcf_id: UUID,
        source_id: UUID,
        assembly: str,
        coordinate_source: CoordinateSource,
        database_path: Path,
    ) -> int:
        await self.repository.clear_annotations(vcf_id, source_id)
        index = sqlite3.connect(database_path)
        matched_count = 0
        rows = []
        try:
            async for variant in self.repository.iter_variants(vcf_id):
                if variant.alt is None:
                    continue
                matches = index.execute(
                    "SELECT gene, significance FROM clinvar "
                    "WHERE chrom=? AND pos=? AND ref=? AND alt=? ORDER BY gene, significance",
                    (normalize_chromosome(variant.chrom), variant.pos, variant.ref, variant.alt),
                ).fetchall()
                if matches:
                    matched_count += 1
                for gene, significance in matches:
                    rows.append(
                        {
                            "variant_id": variant.variant_id,
                            "annotation_file_id": source_id,
                            "gene": gene,
                            "clinical_significance": significance,
                            "assembly": assembly,
                            "coordinate_source": coordinate_source.value,
                        }
                    )
                    if len(rows) >= 1000:
                        await self.repository.save_annotations(rows)
                        rows.clear()
            if rows:
                await self.repository.save_annotations(rows)
            return matched_count
        finally:
            index.close()
