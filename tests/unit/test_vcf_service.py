import asyncio
import threading
from pathlib import Path
from unittest.mock import create_autospec
from uuid import uuid4

import pytest

from app.repositories.files import VcfRepository
from app.services.files import VcfService
from tests.samples import vcf_bytes, vcf_record


@pytest.mark.anyio
async def test_vcf_upload_stops_producer_blocked_on_a_full_queue(monkeypatch):
    repository = create_autospec(VcfRepository, instance=True, spec_set=True)
    repository.project_exists.return_value = True
    staged_paths: list[Path] = []
    full_queue = threading.Event()
    submit = asyncio.run_coroutine_threadsafe

    def observe_queue_timeout(coroutine, loop):
        future = submit(coroutine, loop)
        result = future.result

        def observe_result(timeout=None):
            try:
                return result(timeout)
            except TimeoutError:
                full_queue.set()
                raise

        future.result = observe_result
        return future

    monkeypatch.setattr(asyncio, "run_coroutine_threadsafe", observe_queue_timeout)

    async def fail_after_first_row(record, variants, path):
        staged_paths.append(path)
        assert path.exists()
        try:
            assert (await anext(variants)).pos == 1
            assert await asyncio.to_thread(full_queue.wait, 5), "producer never hit backpressure"
        finally:
            await variants.aclose()
        raise OSError("insert failed")

    repository.create.side_effect = fail_after_first_row
    service = VcfService(repository)

    async def chunks():
        yield vcf_bytes(*(vcf_record(pos) for pos in range(1, 201)))

    with pytest.raises(OSError, match="insert failed"):
        await service.upload_file(uuid4(), "sample.vcf", chunks(), 128_000)

    assert len(staged_paths) == 1
    assert not staged_paths[0].exists()
