from app.core.config import Settings
from app.infrastructure.s3 import create_s3_client, ensure_local_bucket


def main() -> None:
    settings = Settings()
    ensure_local_bucket(create_s3_client(settings), settings.S3_BUCKET_NAME)


if __name__ == "__main__":
    main()
