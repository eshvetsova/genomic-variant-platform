from collections.abc import AsyncIterable
from pathlib import Path
from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.file_storage import (
    DeleteAfterCommitStorage,
    FileStorage,
    upload_file_record,
)
from app.models.annotation import AnnotationFile
from app.models.project import Project
from app.models.vcf import Variant, VcfFile
from app.parsers.vcf import ParsedVariant
from app.repositories.files import VcfRepository


class SqlAlchemyVcfRepository(VcfRepository):
    def __init__(self, session: AsyncSession, storage: FileStorage):
        self.session, self.storage = session, storage

    async def project_exists(self, project_id: UUID) -> bool:
        return await self.session.get(Project, project_id) is not None

    async def list(self, project_id: UUID, limit: int, offset: int):
        result = await self.session.scalars(
            select(VcfFile)
            .where(VcfFile.project_id == project_id)
            .order_by(VcfFile.uploaded_at.desc(), VcfFile.vcf_file_id)
            .limit(limit)
            .offset(offset)
        )
        return result.all()

    async def get(self, project_id: UUID, vcf_id: UUID):
        return await self.session.scalar(
            select(VcfFile).where(VcfFile.project_id == project_id, VcfFile.vcf_file_id == vcf_id)
        )

    async def list_variants(self, vcf_id: UUID, limit: int, offset: int):
        result = await self.session.scalars(
            select(Variant)
            .where(Variant.vcf_file_id == vcf_id)
            .order_by(Variant.variant_id)
            .limit(limit)
            .offset(offset)
        )
        return result.all()

    async def create(
        self, record: VcfFile, variants: AsyncIterable[ParsedVariant], path: Path
    ) -> VcfFile:
        async def stage():
            self.session.add(record)
            await self.session.flush()
            batch = []
            count = 0
            try:
                async for variant in variants:
                    count += 1
                    batch.append(variant)
                    if len(batch) == 1000:
                        await self._insert_variants(record, batch)
                        batch = []
                if batch:
                    await self._insert_variants(record, batch)
            finally:
                await variants.aclose()
            record.variant_count = count
            await self.session.flush()
            await self.session.refresh(record)

        await upload_file_record(self.session, self.storage, record.s3_key, path, stage)
        return record

    async def _insert_variants(self, record: VcfFile, batch: list[ParsedVariant]) -> None:
        rows = [
            dict(
                vcf_file_id=record.vcf_file_id,
                chrom=variant.chrom,
                pos=variant.pos,
                vcf_id=variant.vcf_id,
                ref=variant.ref,
                alt=variant.alt,
                qual=variant.qual,
                filter=variant.filter,
                af=variant.af,
                info=variant.info,
            )
            for variant in batch
        ]
        await self.session.execute(insert(Variant), rows)

    async def delete(self, project_id: UUID, vcf_id: UUID) -> bool:
        record = await self.get(project_id, vcf_id)
        if record is None:
            return False
        await DeleteAfterCommitStorage(self.storage).delete_record(
            self.session, record, record.s3_key
        )
        return True


class SqlAlchemyAnnotationRepository:
    def __init__(self, session: AsyncSession, storage: FileStorage):
        self.session, self.storage = session, storage

    async def project_exists(self, project_id: UUID) -> bool:
        return await self.session.get(Project, project_id) is not None

    async def list(self, project_id: UUID, limit: int, offset: int):
        result = await self.session.scalars(
            select(AnnotationFile)
            .where(AnnotationFile.project_id == project_id)
            .order_by(AnnotationFile.uploaded_at.desc(), AnnotationFile.annotation_file_id)
            .limit(limit)
            .offset(offset)
        )
        return result.all()

    async def get(self, project_id: UUID, annotation_id: UUID):
        return await self.session.scalar(
            select(AnnotationFile).where(
                AnnotationFile.project_id == project_id,
                AnnotationFile.annotation_file_id == annotation_id,
            )
        )

    async def create(self, record: AnnotationFile, path: Path) -> AnnotationFile:
        async def stage():
            self.session.add(record)
            await self.session.flush()
            await self.session.refresh(record)

        await upload_file_record(self.session, self.storage, record.s3_key, path, stage)
        return record

    async def delete(self, project_id: UUID, annotation_id: UUID) -> bool:
        record = await self.get(project_id, annotation_id)
        if record is None:
            return False
        await DeleteAfterCommitStorage(self.storage).delete_record(
            self.session, record, record.s3_key
        )
        return True
