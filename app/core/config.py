from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    PROJECT_NAME: str = "Genomic Variant Analysis Platform"
    API_V1_STR: str = "/api/v1"
    DATABASE_URL: SecretStr = SecretStr(
        "postgresql+asyncpg://postgres:postgres@localhost:5432/variants_db"
    )
    LOG_LEVEL: str = "INFO"
    AWS_REGION: str = "eu-north-1"
    AWS_ACCESS_KEY_ID: str | None = None
    AWS_SECRET_ACCESS_KEY: SecretStr | None = None
    S3_BUCKET_NAME: str = "genomic-variants-local"
    S3_ENDPOINT_URL: str | None = None
    MAX_UPLOAD_BYTES: int = 104_857_600
