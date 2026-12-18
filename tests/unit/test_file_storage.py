import asyncio
import logging
import threading

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from app.core.config import Settings
from app.infrastructure.file_storage import (
    AfterCommit,
    DeleteAfterCommitStorage,
    InMemoryFileStorage,
    S3FileStorage,
    StoredObjectNotFoundError,
    upload_file_record,
    upload_record,
)
from app.infrastructure.s3 import create_s3_client, ensure_local_bucket


@pytest.mark.anyio
async def test_in_memory_storage_put_delete_and_delete_many(anyio_backend):
    storage = InMemoryFileStorage()
    await storage.put("a", b"one")
    await storage.put("b", b"two")
    await storage.delete_many(["a", "b", "missing"])
    assert storage.files == {}


@pytest.mark.anyio
async def test_after_commit_does_not_delete_until_run(anyio_backend):
    storage = InMemoryFileStorage()
    await storage.put("key", b"contents")
    after = AfterCommit()
    DeleteAfterCommitStorage(storage).schedule_delete(after, "key")
    assert "key" in storage.files
    await after.run()
    assert "key" not in storage.files


@pytest.mark.anyio
async def test_failed_after_commit_delete_is_logged_at_error(caplog, anyio_backend):
    class BrokenStorage(InMemoryFileStorage):
        async def delete(self, key: str) -> None:
            raise OSError("storage unavailable")

    after = AfterCommit()
    DeleteAfterCommitStorage(BrokenStorage()).schedule_delete(after, "key")
    with caplog.at_level("ERROR", logger="app.infrastructure.file_storage"):
        await after.run()
    assert any(record.levelname == "ERROR" for record in caplog.records)


@pytest.mark.anyio
async def test_upload_rows_are_staged_before_storage_and_commit(anyio_backend):
    events = []

    class Session:
        async def flush(self):
            events.append("flush")

        async def commit(self):
            events.append("commit")

        async def rollback(self):
            events.append("rollback")

    class Storage(InMemoryFileStorage):
        async def put(self, key, content):
            events.append("put")
            await super().put(key, content)

    async def stage_rows():
        events.append("stage")

    await upload_record(Session(), Storage(), "key", b"bytes", stage_rows)
    assert events == ["stage", "flush", "put", "commit"]


@pytest.mark.anyio
async def test_upload_failure_rolls_back_and_cleans_up(anyio_backend):
    class Session:
        rolled_back = False

        async def flush(self):
            pass

        async def commit(self):
            raise RuntimeError("commit failed")

        async def rollback(self):
            self.rolled_back = True

    storage = InMemoryFileStorage()

    async def stage_rows():
        pass

    session = Session()
    with pytest.raises(RuntimeError, match="commit failed"):
        await upload_record(session, storage, "key", b"data", stage_rows)
    assert session.rolled_back
    assert storage.files == {}


@pytest.mark.anyio
async def test_upload_stage_failure_rolls_back_before_storage(anyio_backend):
    class Session:
        rolled_back = False

        async def flush(self):
            raise ValueError("invalid row")

        async def rollback(self):
            self.rolled_back = True

    async def stage_rows():
        pass

    storage = InMemoryFileStorage()
    session = Session()
    with pytest.raises(ValueError, match="invalid row"):
        await upload_record(session, storage, "key", b"data", stage_rows)
    assert session.rolled_back
    assert storage.files == {}


@pytest.mark.anyio
async def test_upload_cleanup_failure_is_logged(caplog, anyio_backend):
    class Session:
        async def flush(self):
            pass

        async def commit(self):
            raise RuntimeError("commit failed")

        async def rollback(self):
            pass

    class BrokenStorage(InMemoryFileStorage):
        async def put(self, key, content):
            pass

        async def delete(self, key):
            raise OSError("delete failed")

    async def stage_rows():
        pass

    with caplog.at_level("ERROR", logger="app.infrastructure.file_storage"):
        with pytest.raises(RuntimeError, match="commit failed"):
            await upload_record(Session(), BrokenStorage(), "key", b"data", stage_rows)
    assert "Failed to remove uploaded object" in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_file_upload_recovers_from_commit_failure(tmp_path, caplog, cleanup_fails):
    class Session:
        rolled_back = False

        async def flush(self):
            pass

        async def commit(self):
            raise RuntimeError("commit failed")

        async def rollback(self):
            self.rolled_back = True

    class Storage(InMemoryFileStorage):
        async def delete(self, key):
            if cleanup_fails:
                raise OSError("delete failed")
            await super().delete(key)

    async def stage_rows():
        pass

    path = tmp_path / "source.vcf"
    path.write_bytes(b"contents")
    storage = Storage()
    session = Session()
    with caplog.at_level(logging.ERROR, logger="app.infrastructure.file_storage"):
        with pytest.raises(RuntimeError, match="commit failed"):
            await upload_file_record(session, storage, "upload", path, stage_rows)

    assert session.rolled_back
    assert ("upload" in storage.files) is cleanup_fails
    assert ("Failed to remove uploaded object" in caplog.text) is cleanup_fails


@pytest.mark.anyio
async def test_delete_record_commit_failure_keeps_s3_object(anyio_backend):
    class Session:
        async def delete(self, _record):
            pass

        async def commit(self):
            raise RuntimeError("commit failed")

        async def rollback(self):
            self.rolled_back = True

    storage = InMemoryFileStorage()
    await storage.put("key", b"data")
    session = Session()
    with pytest.raises(RuntimeError, match="commit failed"):
        await DeleteAfterCommitStorage(storage).delete_record(session, object(), "key")
    assert session.rolled_back
    assert storage.files["key"] == b"data"


@pytest.mark.anyio
async def test_s3_storage_uses_moto_and_runs_boto_calls_in_worker_thread(anyio_backend):
    caller_thread = threading.get_ident()
    observed_threads = []
    with mock_aws():
        client = boto3.client(
            "s3",
            region_name="us-east-1",
            aws_access_key_id="test",
            aws_secret_access_key="test",
        )
        client.create_bucket(Bucket="unit-storage")
        original_put = client.put_object

        def observe_put(**kwargs):
            observed_threads.append(threading.get_ident())
            return original_put(**kwargs)

        client.put_object = observe_put
        storage = S3FileStorage(Settings(S3_BUCKET_NAME="unit-storage"), client=client)
        await storage.put("one", b"first")
        body = client.get_object(Bucket="unit-storage", Key="one")["Body"].read()
        assert body == b"first"
        await storage.delete("one")
        await storage.put("two", b"second")
        await storage.delete_many(["one", "two"])
        assert observed_threads and all(thread != caller_thread for thread in observed_threads)
        assert client.list_objects_v2(Bucket="unit-storage").get("Contents") is None


@pytest.mark.anyio
async def test_s3_storage_downloads_to_a_local_file(tmp_path, anyio_backend):
    with mock_aws():
        client = boto3.client(
            "s3", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test"
        )
        client.create_bucket(Bucket="unit-storage")
        storage = S3FileStorage(Settings(S3_BUCKET_NAME="unit-storage"), client=client)
        source = tmp_path / "source.tsv.gz"
        source.write_bytes(b"\x1f\x8b\x00\xff")
        target = tmp_path / "local.tsv.gz"
        await storage.put_file("annotations/test.tsv.gz", source)

        await storage.download_file("annotations/test.tsv.gz", target)

        assert target.read_bytes() == source.read_bytes()
        with pytest.raises(StoredObjectNotFoundError, match="annotations/missing.tsv"):
            await storage.download_file("annotations/missing.tsv", target)


@pytest.mark.anyio
async def test_s3_download_preserves_access_denied_error(tmp_path, anyio_backend):
    class DeniedClient:
        def download_fileobj(self, bucket, key, target):
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "HeadObject")

    storage = S3FileStorage(Settings(S3_BUCKET_NAME="unit-storage"), client=DeniedClient())
    with pytest.raises(ClientError, match="AccessDenied"):
        await storage.download_file("annotations/private.tsv", tmp_path / "private.tsv")


@pytest.mark.anyio
async def test_s3_storage_creates_client_lazily_under_moto(anyio_backend):
    with mock_aws():
        settings = Settings(
            AWS_REGION="us-east-1",
            AWS_ACCESS_KEY_ID="test",
            AWS_SECRET_ACCESS_KEY="test",
            S3_BUCKET_NAME="lazy-storage",
            S3_ENDPOINT_URL=None,
        )
        client = boto3.client(
            "s3",
            region_name="us-east-1",
            aws_access_key_id="test",
            aws_secret_access_key="test",
        )
        client.create_bucket(Bucket="lazy-storage")
        storage = S3FileStorage(settings)
        assert storage._client is None
        await storage.put("file", b"data")
        assert storage._client is not None


@pytest.mark.anyio
async def test_s3_delete_many_aggregates_batch_errors(anyio_backend):
    class Client:
        def __init__(self):
            self.calls = 0

        def delete_objects(self, **_kwargs):
            self.calls += 1
            return {"Errors": [{"Key": "bad", "Code": "AccessDenied"}]}

    storage = S3FileStorage(Settings(S3_BUCKET_NAME="bucket"), client=Client())
    with pytest.raises(RuntimeError, match="delete batches failed"):
        await storage.delete_many([f"key-{index}" for index in range(1001)])
    assert storage.client.calls == 2


@pytest.mark.anyio
async def test_s3_delete_many_skips_empty_batch_if_pending_keys_are_removed():
    keys = [f"key-{index}" for index in range(1001)]
    batches = []

    class Client:
        def delete_objects(self, *, Bucket, Delete):
            batches.append(Delete["Objects"])
            del keys[1000:]
            return {}

    storage = S3FileStorage(Settings(S3_BUCKET_NAME="bucket"), client=Client())
    await storage.delete_many(keys)

    assert [len(batch) for batch in batches] == [1000]


def test_s3_client_configuration_and_bucket_initializer_with_moto():
    with mock_aws():
        settings = Settings(
            AWS_REGION="us-east-1",
            AWS_ACCESS_KEY_ID="test",
            AWS_SECRET_ACCESS_KEY="test",
            S3_BUCKET_NAME="initializer-test",
            S3_ENDPOINT_URL=None,
        )
        client = create_s3_client(settings)
        ensure_local_bucket(client, settings.S3_BUCKET_NAME)
        ensure_local_bucket(client, settings.S3_BUCKET_NAME)
        assert (
            client.head_bucket(Bucket=settings.S3_BUCKET_NAME)["ResponseMetadata"]["HTTPStatusCode"]
            == 200
        )


@pytest.mark.parametrize("region", ["us-east-1", "eu-north-1", "eu-west-1"])
def test_bucket_initializer_handles_region_constraints_with_moto(region):
    with mock_aws():
        client = boto3.client(
            "s3",
            region_name=region,
            aws_access_key_id="test",
            aws_secret_access_key="test",
        )
        bucket_name = f"regional-bucket-{region}"
        ensure_local_bucket(client, bucket_name)
        assert client.head_bucket(Bucket=bucket_name)["ResponseMetadata"]["HTTPStatusCode"] == 200


def test_s3_client_rejects_half_configured_credentials():
    settings = Settings(AWS_ACCESS_KEY_ID="only-access-key", AWS_SECRET_ACCESS_KEY=None)
    with pytest.raises(ValueError, match="must be set together"):
        create_s3_client(settings)


def test_s3_client_uses_path_style_for_custom_endpoint():
    settings = Settings(
        AWS_REGION="us-east-1",
        AWS_ACCESS_KEY_ID="test",
        AWS_SECRET_ACCESS_KEY="test",
        S3_ENDPOINT_URL="http://s3.test.local",
    )
    client = create_s3_client(settings)
    assert client.meta.endpoint_url == "http://s3.test.local"
    assert client.meta.config.s3["addressing_style"] == "path"


def test_s3_client_uses_default_credential_chain_when_unconfigured():
    with mock_aws():
        client = create_s3_client(
            Settings(
                AWS_REGION="us-east-1",
                AWS_ACCESS_KEY_ID=None,
                AWS_SECRET_ACCESS_KEY=None,
                S3_ENDPOINT_URL=None,
            )
        )
        assert client.meta.region_name == "us-east-1"


def test_bucket_initializer_reraises_non_missing_bucket_errors():
    class FailingClient:
        def head_bucket(self, **_kwargs):
            raise ClientError(
                {"ResponseMetadata": {"HTTPStatusCode": 500}, "Error": {"Code": "InternalError"}},
                "HeadBucket",
            )

    with pytest.raises(ClientError):
        ensure_local_bucket(FailingClient(), "bucket")


def test_s3_delete_many_handles_empty_input():
    assert asyncio.run(_delete_empty()) is None


async def _delete_empty():
    storage = InMemoryFileStorage()
    await storage.delete_many([])
