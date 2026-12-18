from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import Settings


def create_s3_client(settings: Settings):
    client_options: dict[str, Any] = {"region_name": settings.AWS_REGION}
    if settings.S3_ENDPOINT_URL:
        client_options["endpoint_url"] = settings.S3_ENDPOINT_URL
        client_options["config"] = Config(s3={"addressing_style": "path"})
    if bool(settings.AWS_ACCESS_KEY_ID) != bool(settings.AWS_SECRET_ACCESS_KEY):
        raise ValueError("AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY must be set together")
    if settings.AWS_ACCESS_KEY_ID and settings.AWS_SECRET_ACCESS_KEY:
        client_options["aws_access_key_id"] = settings.AWS_ACCESS_KEY_ID
        client_options["aws_secret_access_key"] = settings.AWS_SECRET_ACCESS_KEY.get_secret_value()
    return boto3.client("s3", **client_options)


def ensure_local_bucket(client, bucket_name: str) -> None:
    try:
        client.head_bucket(Bucket=bucket_name)
    except ClientError as exc:
        status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        error_code = exc.response.get("Error", {}).get("Code")
        if status_code != 404 and error_code not in {"404", "NoSuchBucket"}:
            raise
        create_options: dict[str, Any] = {"Bucket": bucket_name}
        region = getattr(client.meta, "region_name", None)
        if region and region != "us-east-1":
            create_options["CreateBucketConfiguration"] = {"LocationConstraint": region}
        client.create_bucket(**create_options)
