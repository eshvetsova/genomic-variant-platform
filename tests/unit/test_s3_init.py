import runpy
from unittest.mock import Mock

import boto3
from moto import mock_aws

from app.infrastructure import s3_init


def test_s3_init_creates_bucket_from_configured_settings(monkeypatch):
    settings = Mock(S3_BUCKET_NAME="test-bucket")
    client = object()
    ensure = Mock()
    monkeypatch.setattr(s3_init, "Settings", lambda: settings)
    monkeypatch.setattr(s3_init, "create_s3_client", lambda value: client)
    monkeypatch.setattr(s3_init, "ensure_local_bucket", ensure)
    s3_init.main()
    ensure.assert_called_once_with(client, "test-bucket")


def test_s3_init_module_entry_point_creates_local_bucket(monkeypatch):
    for key, value in {
        "AWS_REGION": "us-east-1",
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "S3_BUCKET_NAME": "entry-point-bucket",
        "S3_ENDPOINT_URL": "",
    }.items():
        monkeypatch.setenv(key, value)
    with mock_aws():
        runpy.run_path("app/infrastructure/s3_init.py", run_name="__main__")
        client = boto3.client(
            "s3",
            region_name="us-east-1",
            aws_access_key_id="test",
            aws_secret_access_key="test",
        )
        assert (
            client.head_bucket(Bucket="entry-point-bucket")["ResponseMetadata"]["HTTPStatusCode"]
            == 200
        )
