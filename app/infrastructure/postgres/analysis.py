from collections.abc import AsyncIterator
from itertools import pairwise
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    delete,
    distinct,
    func,
    literal,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.domain.analysis import (
    AlleleFrequencyBucket,
    AlleleFrequencyDistribution,
    ClinicalSignificanceCount,
    GeneCount,
    HighRiskVariantQuery,
    QualityStatistics,
    VariantQuery,
    VcfSummary,
)
from app.models.annotation import AnnotationFile, VariantAnnotation
from app.models.vcf import Variant, VcfFile
from app.repositories.analysis import AnalysisRepository, AnnotatedVariant, VcfSummaryResult

AF_BUCKET_EDGES = (0.0, 0.01, 0.05, 0.10, 0.50, 1.0)


def _normalize_significance(value: ColumnElement[str | None]) -> ColumnElement[str]:
    return func.regexp_replace(func.lower(func.btrim(value)), "[[:space:]_]+", "_", "g")


class SqlAlchemyAnalysisRepository(AnalysisRepository):
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_vcf(self, vcf_id: UUID) -> VcfFile | None:
        return await self.session.get(VcfFile, vcf_id)

    async def get_vcf_for_update(self, vcf_id: UUID) -> VcfFile | None:
        return await self.session.get(VcfFile, vcf_id, with_for_update=True)

    async def list_annotation_files(self, project_id: UUID) -> list[AnnotationFile]:
        result = await self.session.scalars(
            select(AnnotationFile)
            .where(AnnotationFile.project_id == project_id)
            .order_by(AnnotationFile.uploaded_at, AnnotationFile.annotation_file_id)
        )
        return list(result.all())

    async def iter_variants(self, vcf_id: UUID) -> AsyncIterator[Variant]:
        last_id = 0
        while True:
            result = await self.session.scalars(
                select(Variant)
                .where(Variant.vcf_file_id == vcf_id, Variant.variant_id > last_id)
                .order_by(Variant.variant_id)
                .limit(1000)
            )
            batch = result.all()
            if not batch:
                return
            for variant in batch:
                yield variant
            last_id = batch[-1].variant_id

    async def query_variants(self, vcf_id: UUID, filters: VariantQuery) -> list[AnnotatedVariant]:
        query = select(Variant).where(Variant.vcf_file_id == vcf_id)
        if filters.min_quality is not None:
            query = query.where(Variant.qual >= filters.min_quality)
        if filters.max_quality is not None:
            query = query.where(Variant.qual <= filters.max_quality)
        if filters.min_af is not None:
            query = query.where(Variant.af >= filters.min_af)
        if filters.max_af is not None:
            query = query.where(Variant.af <= filters.max_af)
        if filters.chrom is not None:
            query = query.where(Variant.chrom == filters.chrom)
        if filters.gene is not None or filters.significance is not None:
            matches = select(1).where(
                VariantAnnotation.variant_id == Variant.variant_id,
                VariantAnnotation.assembly.is_not(None),
            )
            if filters.gene is not None:
                matches = matches.where(VariantAnnotation.gene == filters.gene)
            if filters.significance is not None:
                matches = matches.where(
                    _normalize_significance(VariantAnnotation.clinical_significance)
                    == _normalize_significance(literal(filters.significance))
                )
            query = query.where(matches.exists())

        # Page variants before joining their annotations so duplicates cannot consume page slots.
        page = query.order_by(Variant.variant_id).limit(filters.limit).offset(filters.offset)
        return await self._load_annotated_variants(page)

    async def list_high_risk_variants(
        self, vcf_file_id: UUID, filters: HighRiskVariantQuery
    ) -> list[AnnotatedVariant]:
        normalized_significance = _normalize_significance(VariantAnnotation.clinical_significance)
        is_high_risk_label = normalized_significance.in_(
            ("pathogenic", "likely_pathogenic", "pathogenic/likely_pathogenic")
        )
        qualifying_annotation = (
            select(1)
            .where(
                VariantAnnotation.variant_id == Variant.variant_id,
                VariantAnnotation.assembly.is_not(None),
                is_high_risk_label,
            )
            .exists()
        )
        query = select(Variant).where(
            Variant.vcf_file_id == vcf_file_id,
            Variant.qual >= filters.min_qual,
            Variant.af >= filters.min_af,
            qualifying_annotation,
        )
        page = query.order_by(Variant.variant_id).limit(filters.limit).offset(filters.offset)
        return await self._load_annotated_variants(page, is_high_risk_label)

    async def _load_annotated_variants(
        self, query: Select[tuple[Variant]], *annotation_filters: ColumnElement[bool]
    ) -> list[AnnotatedVariant]:
        selected_variant = aliased(Variant, query.subquery())
        rows = await self.session.execute(
            select(selected_variant, VariantAnnotation)
            .outerjoin(
                VariantAnnotation,
                and_(
                    VariantAnnotation.variant_id == selected_variant.variant_id,
                    VariantAnnotation.assembly.is_not(None),
                    *annotation_filters,
                ),
            )
            .order_by(selected_variant.variant_id, VariantAnnotation.annotation_id)
        )
        results: dict[int, AnnotatedVariant] = {}
        for variant, annotation in rows:
            if variant.variant_id not in results:
                results[variant.variant_id] = AnnotatedVariant(variant, [])
            if annotation is not None:
                results[variant.variant_id].annotations.append(annotation)
        return list(results.values())

    async def summarize(self, vcf_file_id: UUID) -> VcfSummaryResult | None:
        variants = (
            select(Variant.variant_id, Variant.qual, Variant.af)
            .where(Variant.vcf_file_id == vcf_file_id)
            .cte("vcf_variants")
        )
        af = variants.c.af
        bounds = list(pairwise(AF_BUCKET_EDGES))
        bucket_counts = [
            func.count().filter(af >= lower, af <= upper if upper == 1.0 else af < upper)
            for lower, upper in bounds
        ]
        stats = select(
            func.count().label("total"),
            func.avg(variants.c.qual).label("mean_quality"),
            func.percentile_cont(0.5).within_group(variants.c.qual).label("median_quality"),
            func.min(variants.c.qual).label("min_quality"),
            func.max(variants.c.qual).label("max_quality"),
            func.count().filter(af.is_(None)).label("missing_af"),
            *(count.label(f"af_bucket_{index}") for index, count in enumerate(bucket_counts)),
        ).subquery()

        annotations = (
            select(
                VariantAnnotation.variant_id,
                VariantAnnotation.gene,
                VariantAnnotation.clinical_significance.label("significance"),
            )
            .join(variants, VariantAnnotation.variant_id == variants.c.variant_id)
            .where(VariantAnnotation.assembly.is_not(None))
            .cte("vcf_annotations")
        )
        variant_count = func.count(distinct(annotations.c.variant_id)).label("variant_count")
        genes = (
            select(annotations.c.gene, variant_count)
            .where(annotations.c.gene.is_not(None))
            .group_by(annotations.c.gene)
            .order_by(variant_count.desc(), annotations.c.gene)
            .limit(10)
            .subquery()
        )
        significance = (
            select(annotations.c.significance, variant_count)
            .where(annotations.c.significance.is_not(None))
            .group_by(annotations.c.significance)
            .subquery()
        )
        top_genes = select(
            func.json_agg(
                aggregate_order_by(
                    func.row_to_json(genes.table_valued()),
                    genes.c.variant_count.desc(),
                    genes.c.gene,
                )
            )
        ).scalar_subquery()
        significance_counts = select(
            func.json_agg(
                aggregate_order_by(
                    func.row_to_json(significance.table_valued()),
                    significance.c.significance,
                )
            )
        ).scalar_subquery()

        # Read the status and aggregates in the same snapshot as annotation commits.
        result = await self.session.execute(
            select(
                stats,
                VcfFile.annotation_completed,
                case((VcfFile.annotation_completed, top_genes)).label("top_genes"),
                case((VcfFile.annotation_completed, significance_counts)).label(
                    "clinical_significance"
                ),
            )
            .select_from(VcfFile)
            .join(stats, true())
            .where(VcfFile.vcf_file_id == vcf_file_id)
        )
        row = result.mappings().one_or_none()
        if row is None:
            return None

        buckets = [
            AlleleFrequencyBucket(lower, upper, upper == 1.0, row[f"af_bucket_{index}"])
            for index, (lower, upper) in enumerate(bounds)
        ]
        return VcfSummaryResult(
            annotation_completed=row["annotation_completed"],
            summary=VcfSummary(
                total_variant_count=row["total"],
                quality=QualityStatistics(
                    row["mean_quality"],
                    row["median_quality"],
                    row["min_quality"],
                    row["max_quality"],
                ),
                allele_frequency=AlleleFrequencyDistribution(
                    buckets=buckets,
                    missing_count=row["missing_af"],
                    out_of_range_count=row["total"]
                    - row["missing_af"]
                    - sum(bucket.variant_count for bucket in buckets),
                ),
                top_genes=[GeneCount(**item) for item in row["top_genes"] or []],
                clinical_significance=[
                    ClinicalSignificanceCount(**item) for item in row["clinical_significance"] or []
                ],
            ),
        )

    async def save_annotations(self, rows: list[dict]) -> None:
        if not rows:
            return
        statement = insert(VariantAnnotation).values(rows)
        statement = statement.on_conflict_do_nothing(constraint="uq_annotations_classification")
        await self.session.execute(statement)

    async def clear_annotations(self, vcf_id: UUID, annotation_file_id: UUID) -> None:
        await self.session.execute(
            delete(VariantAnnotation).where(
                VariantAnnotation.annotation_file_id == annotation_file_id,
                VariantAnnotation.variant_id.in_(
                    select(Variant.variant_id).where(Variant.vcf_file_id == vcf_id)
                ),
            )
        )

    async def complete_annotation(self, vcf: VcfFile) -> None:
        vcf.annotation_completed = True
        await self.session.commit()
