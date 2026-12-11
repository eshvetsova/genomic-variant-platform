import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Protocol

from botocore.exceptions import ClientError

from app.core.config import Settings

logger = logging.getLogger(__name__)


class StoredObjectNotFoundError(FileNotFoundError):
    """A file record points to an object unavailable in the configured storage."""


class FileStorage(Protocol):
    async def put(self, key: str, content: bytes) -> None: ...

    async def put_file(self, key: str, path: Path) -> None: ...

    async def download_file(self, key: str, path: Path) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def delete_many(self, keys: list[str]) -> None: ...


class S3FileStorage:
    def __init__(self, settings: Settings, client=None) -> None:
        self._settings = settings
        self._client = client
        self.bucket = settings.S3_BUCKET_NAME

    @property
    def client(self):
        if self._client is None:
            from app.infrastructure.s3 import create_s3_client

            self._client = create_s3_client(self._settings)
        return self._client

    async def put(self, key: str, content: bytes) -> None:
        await asyncio.to_thread(
            self.client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=content,
        )

    async def put_file(self, key: str, path: Path) -> None:
        def upload() -> None:
            with path.open("rb") as body:
                self.client.upload_fileobj(body, self.bucket, key)

        await asyncio.to_thread(upload)

    async def download_file(self, key: str, path: Path) -> None:
        def download() -> None:
            with path.open("wb") as target:
                self.client.download_fileobj(self.bucket, key, target)

        try:
            await asyncio.to_thread(download)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"404", "NotFound", "NoSuchKey", "NoSuchBucket"}:
                raise StoredObjectNotFoundError(key) from exc
            raise

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=key)

    async def delete_many(self, keys: list[str]) -> None:
        failures: list[str] = []
        for offset in range(0, len(keys), 1000):
            batch = keys[offset : offset + 1000]
            if batch:
                try:
                    await asyncio.to_thread(self._delete_batch, batch)
                except Exception as exc:
                    failures.append(str(exc))
        if failures:
            raise RuntimeError("One or more S3 delete batches failed: " + "; ".join(failures))

    def _delete_batch(self, keys: list[str]) -> None:
        response = self.client.delete_objects(
            Bucket=self.bucket,
            Delete={"Objects": [{"Key": key} for key in keys], "Quiet": True},
        )
        if response.get("Errors"):
            raise RuntimeError(f"S3 failed to delete objects: {response['Errors']!r}")


class InMemoryFileStorage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def put(self, key: str, content: bytes) -> None:
        self.files[key] = content

    async def put_file(self, key: str, path: Path) -> None:
        self.files[key] = await asyncio.to_thread(path.read_bytes)

    async def download_file(self, key: str, path: Path) -> None:
        try:
            content = self.files[key]
        except KeyError as exc:
            raise StoredObjectNotFoundError(key) from exc
        await asyncio.to_thread(path.write_bytes, content)

    async def delete(self, key: str) -> None:
        self.files.pop(key, None)

    async def delete_many(self, keys: list[str]) -> None:
        for key in keys:
            await self.delete(key)


class AfterCommit:
    def __init__(self) -> None:
        self._callbacks: list[Callable[[], Awaitable[None]]] = []

    def add(self, callback: Callable[[], Awaitable[None]]) -> None:
        self._callbacks.append(callback)

    async def run(self) -> None:
        callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            try:
                await callback()
            except Exception:
                logger.error("Post-commit file storage operation failed", exc_info=True)


class DeleteAfterCommitStorage:
    def __init__(self, storage: FileStorage) -> None:
        self.storage = storage

    def schedule_delete(self, after_commit: AfterCommit, key: str) -> None:
        after_commit.add(lambda: self.storage.delete(key))

    def schedule_delete_many(self, after_commit: AfterCommit, keys: list[str]) -> None:
        after_commit.add(lambda: self.storage.delete_many(keys))

    async def delete_record(self, session, record, key: str) -> None:
        after_commit = AfterCommit()
        self.schedule_delete(after_commit, key)
        try:
            await session.delete(record)
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        await after_commit.run()


async def upload_record(
    session,
    storage: FileStorage,
    key: str,
    content: bytes,
    stage_rows: Callable[[], Awaitable[None]],
) -> None:
    write_attempted = False
    try:
        await stage_rows()
        await session.flush()
        write_attempted = True
        await storage.put(key, content)
        await session.commit()
    except Exception:
        await session.rollback()
        if write_attempted:
            try:
                await storage.delete(key)
            except Exception:
                logger.error(
                    "Failed to remove uploaded object after DB failure s3_key=%s",
                    key,
                    exc_info=True,
                )
        raise


async def upload_file_record(
    session,
    storage: FileStorage,
    key: str,
    path: Path,
    stage_rows: Callable[[], Awaitable[None]],
) -> None:
    write_attempted = False
    try:
        await stage_rows()
        await session.flush()
        write_attempted = True
        await storage.put_file(key, path)
        await session.commit()
    except Exception:
        await session.rollback()
        if write_attempted:
            try:
                await storage.delete(key)
            except Exception:
                logger.error(
                    "Failed to remove uploaded object after DB failure s3_key=%s",
                    key,
                    exc_info=True,
                )
        raise
