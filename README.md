# Genomic Variant Analysis Platform

A FastAPI REST API for uploading, filtering, annotating, and summarizing VCF files, backed by PostgreSQL and S3-compatible object storage.

## Tech stack

- FastAPI and Python 3.15+
- Poetry
- PostgreSQL (local, AWS RDS, or Docker Compose)
- S3-compatible object storage (Moto locally or AWS S3)
- AWS ECS Fargate

## Local development

Prerequisites: Python 3.15+, Poetry, and Docker Compose for the local Moto S3 emulator. Docker Compose can also run PostgreSQL.

```bash
poetry install --with dev
cp .env.example .env
docker compose up --build
```

The Compose stack starts PostgreSQL and Moto, runs the one-off `s3-init` step to create the local bucket, applies Alembic migrations, then starts the API. The API listens on `http://localhost:8000`. The separate test database listens on `127.0.0.1:5433`; the application database listens on `127.0.0.1:5432`. Moto listens on `127.0.0.1:5001` for host-run development; containers use the internal `http://moto:5000` endpoint.

### Run the API with local PostgreSQL

Install PostgreSQL locally (or use an existing PostgreSQL server) and create an empty database for the app. Then install the Python dependencies, configure the connection URL, start Moto, apply Alembic migrations, and start the API:

```bash
poetry install --with dev
cp .env.example .env
# Edit DATABASE_URL in .env to match your local PostgreSQL user, password, host, port, and database.
docker compose up -d db moto
docker compose run --build --rm s3-init
poetry run alembic upgrade head
poetry run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --reload
```

The `db` and `moto` services start PostgreSQL and the local S3 emulator; `s3-init` creates the bucket. The default `.env.example` URL expects PostgreSQL at `localhost:5432` with user/password `postgres` and database `variants_db`. The migration command creates the schema before the API starts. The API is then available at `http://localhost:8000`, with health check at `http://localhost:8000/health`.

Configure database and service values in `.env`; do not commit that file. Compose passes fixed fake S3 credentials to Moto and does not use AWS credentials. Moto keeps S3 state in memory, so buckets and uploaded objects are cleared when its container restarts. Local uploads need no AWS account or AWS endpoint. Set `S3_ENDPOINT_URL` to empty when connecting to AWS S3, and provide AWS credentials through boto3's normal credential chain. Set `MAX_UPLOAD_BYTES` to change the maximum upload size (default: 104857600). Set `LOG_LEVEL` to `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` to change application logging (default: `INFO`). Compose reads `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB` from `.env` and uses them for the application database and the separate test database (named `variants_test`). The example values are for local development only.

### Tests

Start the isolated test database and run the complete suite, including PostgreSQL integration tests:

```bash
docker compose up -d db-test
TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5433/variants_test poetry run pytest
```

## API routes

Project routes are versioned under `/api/v1`:

- `POST /api/v1/projects/` — create a project
- `GET /api/v1/projects/` — list projects, oldest first
- `DELETE /api/v1/projects/{project_id}/` — delete a project by its UUID
- `POST /api/v1/projects/{project_id}/vcf/` — upload a `.vcf` or `.vcf.gz` as multipart field `file`
- `GET /api/v1/projects/{project_id}/vcf/` — list a project's VCF file metadata (`limit` and `offset` supported)
- `GET /api/v1/projects/{project_id}/vcf/{vcf_id}` — get VCF file metadata and parsed variants
- `DELETE /api/v1/projects/{project_id}/vcf/{vcf_id}` — delete the VCF object, metadata, and variants
- `POST /api/v1/projects/{project_id}/annotation/` — upload a 12-column simplified or full ClinVar TSV/TXT file
- `GET /api/v1/projects/{project_id}/annotation/` — list uploaded annotation file metadata (`limit` and `offset` supported)
- `DELETE /api/v1/projects/{project_id}/annotation/{annotation_id}` — delete the annotation object and metadata
- `GET /api/v1/projects/{project_id}/annotation/{annotation_id}` — get annotation file metadata

`GET /health` is unversioned and is used by the container health check.

OpenAPI documentation is available at `/api/v1/openapi.json`.

### Try file uploads

Set `PROJECT_ID` to an existing project's UUID. Both endpoints accept a multipart upload in the `file` field:

```bash
PROJECT_ID=<project-uuid>
curl -F "file=@sample.vcf" "http://localhost:8000/api/v1/projects/${PROJECT_ID}/vcf/"
curl -F "file=@sample.tsv" "http://localhost:8000/api/v1/projects/${PROJECT_ID}/annotation/"
```

The annotation example uses a supported tab-separated `.tsv` file; `.txt`, `.tsv.gz`, and `.txt.gz` are also accepted.

Duplicate uploads are allowed intentionally; each upload receives its own file ID and storage object. For annotation files, rows with the wrong number of columns reject the upload, while rows with empty required values are skipped and excluded from `entry_count`.

Database schema changes are managed with Alembic. Run `poetry run alembic upgrade head` to apply pending migrations and `poetry run alembic downgrade -1` to reverse the latest migration. The one-off `migrate` Compose service applies migrations before the API starts.

VCF uploads are stored in the configured S3-compatible bucket, and their metadata and parsed variants are stored in PostgreSQL. Multiallelic VCF records are stored as one variant row per alternate allele; `variant_count` counts those rows. Reference-only records with `ALT=.` are retained with a null `alt` value.

Upload routes return `201 Created` with a `Location` header pointing to the uploaded resource's GET route. VCF detail responses page variants with `limit` (1–1000, default 100) and `offset` (default 0). Upload bodies above `MAX_UPLOAD_BYTES` are rejected with `413 Payload Too Large`; invalid inputs return `422`.

ClinVar annotation uploads are validated as tab-separated files, counted, and stored in the configured S3-compatible bucket. The database stores their project association, filename, column format, valid entry count, and upload time.
