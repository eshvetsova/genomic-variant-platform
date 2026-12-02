# Genomic Variant Analysis Platform

A FastAPI REST API for uploading, filtering, annotating, and summarizing VCF files, backed by PostgreSQL and AWS S3.

## Tech stack

- FastAPI and Python 3.15+
- Poetry
- PostgreSQL (AWS RDS or Docker Compose)
- AWS S3
- AWS ECS Fargate

## Local development

Prerequisites: Python 3.15+ and Poetry. Docker Compose is only needed if you want to run PostgreSQL in Docker.

```bash
poetry install --with dev
cp .env.example .env
docker compose up --build
```

The Compose stack starts PostgreSQL, applies pending SQL migrations, then starts the API. The API listens on `http://localhost:8000`. The separate test database listens on `127.0.0.1:5433`; the application database listens on `127.0.0.1:5432`.

### Run the API without Docker

Install PostgreSQL locally (or use an existing PostgreSQL server) and create an empty database for the app. Then install the Python dependencies, configure the connection URL, apply the SQL migrations, and start the API:

```bash
poetry install --with dev
cp .env.example .env
# Edit DATABASE_URL in .env to match your local PostgreSQL user, password, host, port, and database.
poetry run alembic upgrade head
poetry run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --reload
```

The default `.env.example` URL expects PostgreSQL at `localhost:5432` with user/password `postgres` and database `variants_db`. The migration command creates the schema before the API starts. The API is then available at `http://localhost:8000`, with health check at `http://localhost:8000/health`.

Configure local credentials and service values in `.env`; do not commit that file. Set `LOG_LEVEL` there to `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` to change application logging (default: `INFO`). Compose reads `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB` from `.env` and uses them for the application database and the separate test database (named `variants_test`). The example values are for local development only.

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

`GET /health` is unversioned and is used by the container health check.

OpenAPI documentation is available at `/api/v1/openapi.json`.

Database schema changes are managed with Alembic. Run `poetry run alembic upgrade head` to apply pending migrations and `poetry run alembic downgrade -1` to reverse the latest migration. The one-off `migrate` Compose service applies migrations before the API starts.
