import asyncio
import concurrent.futures
import tempfile
import threading
from collections.abc import AsyncIterable
from pathlib import Path, PurePosixPath
from uuid import UUID, uuid4

from app.domain.assembly import resolve_assembly, validate_assembly
from app.domain.errors import (
    InvalidInputError,
    NotFoundError,
    PayloadTooLargeError,
    ProjectNotFoundError,
)
from app.models.annotation import AnnotationFile
from app.models.vcf import VcfFile
from app.parsers.annotation import parse_annotation
from app.parsers.vcf import parse_vcf_stream, read_vcf_assembly
from app.repositories.files import AnnotationRepository, VcfRepository


async def _stage_upload(chunks: AsyncIterable[bytes], max_bytes: int) -> Path:
    handle = tempfile.NamedTemporaryFile(prefix="genomic-upload-", delete=False)
    path = Path(handle.name)
    total = 0
    try:
        with handle:
            async for chunk in chunks:
                total += len(chunk)
                if total > max_bytes:
                    raise PayloadTooLargeError(f"Uploaded file exceeds the {max_bytes} byte limit")
                handle.write(chunk)
        return path
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _filename(original: str, allowed: tuple[str, ...], label: str) -> tuple[str, bool]:
    name = PurePosixPath(original.replace("\\", "/")).name
    lower = name.lower()
    compressed = lower.endswith(tuple(ext + ".gz" for ext in allowed))
    if not name or not (compressed or lower.endswith(allowed)):
        raise InvalidInputError(
            f"File must have a {', '.join(allowed)} extension"
            if label == "vcf"
            else "File must have a .tsv, .txt, .tsv.gz, or .txt.gz extension"
        )
    if len(name) > 255:
        raise InvalidInputError("Filename must be 255 characters or fewer")
    return name, compressed


class VcfService:
    def __init__(self, repository: VcfRepository):
        self.repository = repository

    async def _project(self, project_id):
        if not await self.repository.project_exists(project_id):
            raise ProjectNotFoundError(project_id)

    async def list_files(self, project_id, limit, offset):
        await self._project(project_id)
        return await self.repository.list(project_id, limit, offset)

    async def get_file(self, project_id, file_id, limit, offset):
        await self._project(project_id)
        item = await self.repository.get(project_id, file_id)
        if item is None:
            raise NotFoundError(f"VCF file {file_id} was not found")
        return item, await self.repository.list_variants(file_id, limit, offset)

    async def delete_file(self, project_id, file_id):
        await self._project(project_id)
        if not await self.repository.delete(project_id, file_id):
            raise NotFoundError(f"VCF file {file_id} was not found")

    async def upload_file(
        self,
        project_id: UUID,
        original: str,
        chunks: AsyncIterable[bytes],
        max_bytes: int,
        assembly: str | None = None,
    ):
        await self._project(project_id)
        explicit_assembly = validate_assembly(assembly)
        filename, compressed = _filename(original, (".vcf",), "vcf")
        path = await _stage_upload(chunks, max_bytes)
        try:
            declared_assembly = await asyncio.to_thread(
                read_vcf_assembly, path, compressed=compressed, max_bytes=max_bytes
            )
            resolved_assembly = resolve_assembly(declared_assembly, explicit_assembly)
            sample_count, variants = await asyncio.to_thread(
                parse_vcf_stream, path, compressed=compressed, max_bytes=max_bytes
            )

            async def async_variants():
                loop = asyncio.get_running_loop()
                queue: asyncio.Queue = asyncio.Queue(maxsize=64)
                stopped = threading.Event()

                def send(item):
                    future = asyncio.run_coroutine_threadsafe(queue.put(item), loop)
                    while not stopped.is_set():
                        try:
                            future.result(timeout=0.1)
                            return True
                        except concurrent.futures.TimeoutError:
                            continue
                    future.cancel()
                    return False

                def produce():
                    try:
                        for variant in variants:
                            if stopped.is_set() or not send(("variant", variant)):
                                return
                    except BaseException as exc:
                        send(("error", exc))
                    finally:
                        send(("end", None))

                task = asyncio.create_task(asyncio.to_thread(produce))
                try:
                    while True:
                        kind, value = await queue.get()
                        if kind == "end":
                            break
                        if kind == "error":
                            raise value
                        yield value
                finally:
                    stopped.set()
                    await task

            file_id = uuid4()
            record = VcfFile(
                vcf_file_id=file_id,
                project_id=project_id,
                filename=filename,
                s3_key=f"projects/{project_id}/vcf/{file_id}",
                sample_count=sample_count,
                variant_count=0,
                assembly=resolved_assembly,
            )
            return await self.repository.create(record, async_variants(), path)
        finally:
            path.unlink(missing_ok=True)


class AnnotationService:
    def __init__(self, repository: AnnotationRepository):
        self.repository = repository

    async def _project(self, project_id):
        if not await self.repository.project_exists(project_id):
            raise ProjectNotFoundError(project_id)

    async def list_files(self, project_id, limit, offset):
        await self._project(project_id)
        return await self.repository.list(project_id, limit, offset)

    async def get_file(self, project_id, file_id):
        await self._project(project_id)
        item = await self.repository.get(project_id, file_id)
        if item is None:
            raise NotFoundError(f"Annotation file {file_id} was not found")
        return item

    async def delete_file(self, project_id, file_id):
        await self._project(project_id)
        if not await self.repository.delete(project_id, file_id):
            raise NotFoundError(f"Annotation file {file_id} was not found")

    async def upload_file(
        self,
        project_id: UUID,
        original: str,
        chunks: AsyncIterable[bytes],
        max_bytes: int,
        assembly: str | None = None,
    ):
        await self._project(project_id)
        resolved_assembly = validate_assembly(assembly)
        filename, compressed = _filename(original, (".tsv", ".txt"), "annotation")
        path = await _stage_upload(chunks, max_bytes)
        try:
            parsed = await asyncio.to_thread(
                parse_annotation, path, compressed=compressed, max_bytes=max_bytes
            )
            file_id = uuid4()
            record = AnnotationFile(
                annotation_file_id=file_id,
                project_id=project_id,
                filename=filename,
                s3_key=f"projects/{project_id}/annotation/{file_id}",
                column_format=parsed.column_format,
                entry_count=parsed.entry_count,
                assembly=resolved_assembly,
            )
            return await self.repository.create(record, path)
        finally:
            path.unlink(missing_ok=True)
