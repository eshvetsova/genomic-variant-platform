# Genomic Variant Analysis Platform

A FastAPI REST API for uploading, filtering, annotating, and summarizing VCF files, backed by PostgreSQL and S3-compatible object storage.

## Tech stack

- FastAPI and Python 3.15+
- Poetry
- PostgreSQL 15+ (local, AWS RDS, or Docker Compose)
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

Install PostgreSQL 15+ locally (or use an existing PostgreSQL 15+ server) and create an empty database for the app. Then install the Python dependencies, configure the connection URL, start Moto, apply Alembic migrations, and start the API:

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
- `POST /api/v1/analysis/{vcf_file_id}/annotate` — annotate a VCF with the project's ClinVar files
- `GET /api/v1/analysis/{vcf_file_id}/variants` — query variants and their annotations
- `GET /api/v1/analysis/{vcf_file_id}/summary` — summarize quality, allele frequency, and annotations
- `GET /api/v1/analysis/{vcf_file_id}/high-risk-variants` — report variants meeting quality, AF, and ClinVar significance criteria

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

To annotate a VCF, upload a ClinVar TSV/TXT file to the same project, then run
`POST /api/v1/analysis/{vcf_file_id}/annotate`. The VCF's reference assembly is
stored from recognized `##reference` or `##assembly` metadata or an explicit
`assembly` multipart field on upload. For an existing VCF, annotation checks
the original header if the assembly is missing. Supply `?assembly=GRCh38` on
the annotation request when the original header has no recognized assembly.
A successful run records the assembly. A conflicting assembly returns `422`.

ClinVar matching uses records from the same assembly and matches chromosome,
position, `ReferenceAlleleVCF`, and `AlternateAlleleVCF`. A ClinVar file
without an `Assembly` column needs an explicit `assembly` multipart field
on upload. When the column is present, each row must declare its own assembly
to be eligible.

Files such as `clinvar_simplified.tsv` can use `Start` when the entire
`PositionVCF` column is missing. This fallback only accepts substitutions
between two different single DNA bases (A, C, G, or T). Insertions, deletions,
and other alleles need `PositionVCF` because their `Start` can differ from
the VCF position. When the `PositionVCF` column exists, a blank or invalid
value on a row is skipped.

The annotation response's `warnings` object identifies each usable fallback
file by annotation file ID. Its message is “PositionVCF was not found. Using
Start for single-base substitutions only.” It reports
`skipped_non_snv_rows` for otherwise usable records from the requested
assembly, even on successful runs with zero matches. Variant and high-risk
responses record the source of each match as `coordinate_source: "position_vcf"`
or `coordinate_source: "start"`. The migration records `position_vcf` for
existing assembly-verified matches, which were produced before the fallback.

Annotation reports incompatible files in `skipped_files` and continues with
compatible files. Use repeated `annotation_file_ids` query parameters to
select particular sources. A run with no usable same-assembly records returns
`422`. A run with usable records and zero matches succeeds. The response
counts each matched variant and file pair once, and that pair can contain
multiple distinct gene and significance classifications. Rerunning a source
replaces its prior matches for that VCF.

```bash
curl -F "file=@clinvar.tsv" http://localhost:8000/api/v1/projects/<project_id>/annotation/
curl -X POST "http://localhost:8000/api/v1/analysis/<vcf_file_id>/annotate?assembly=GRCh38"
```

Query variants with inclusive `min_quality`, `max_quality`, `min_af`, and `max_af`
bounds and exact, case-sensitive `chrom`, `gene`, and `significance` filters. Numeric
bounds exclude variants missing the corresponding value. When both annotation filters
are supplied, a single annotation must match both. Each result includes all its verified
annotations. Results are ordered by variant ID and paginated with `limit` (default 50)
and `offset` (default 0).

Annotation is optional. If a request includes `gene` or `significance` before the
VCF's first successful annotation run, it returns `200 OK` with an empty array and an
`X-Annotation-Warning` response header. Successful runs that find zero matches are
recorded and subsequent requests return an empty array without the warning. The
assembly migration retains existing annotations as unverified and resets
completion. Rerun annotation to include verified matches in reports.

```bash
curl -i "http://localhost:8000/api/v1/analysis/<vcf_file_id>/variants?min_quality=30&min_af=0.05&significance=Pathogenic"
```

The summary endpoint counts stored variant rows and reports mean, median, minimum,
and maximum quality over rows with a quality score. Quality statistics are
`null` when no scores are available. Allele frequencies are counted in
`[0, 0.01)`, `[0.01, 0.05)`, `[0.05, 0.10)`, `[0.10, 0.50)`, and `[0.50, 1.00]`,
with separate counts for missing and out-of-range values.

The top 10 genes are ranked by distinct variant count, with alphabetical
tie-breaking. Each clinical significance label also counts distinct variants.
Missing genes and significance labels are returned as `null` on annotations and
omitted from their respective summary counts.
A variant can count toward multiple genes or significance labels. Before
annotation completes, the response includes the numeric summary, empty
annotation summaries, and the `X-Annotation-Warning` header.

The high-risk variants report uses inclusive minimums for quality
(`min_qual=100`) and allele frequency (`min_af=0.1`). A variant must have at
least one annotation labeled `Pathogenic`, `Likely_pathogenic`, or
`Pathogenic/Likely_pathogenic`, matched case-insensitively with spaces and
underscores treated equivalently. Each
qualifying variant appears once, with only its matching annotations. The report
pages matches in variant ID order with `limit` (1–1000, default 50) and
`offset` (default 0). Before annotation completes, it returns
`200 OK` with an empty array and the `X-Annotation-Warning` header.

Upload routes return `201 Created` with a `Location` header pointing to the uploaded resource's GET route. VCF detail responses page variants with `limit` (1–1000, default 100) and `offset` (default 0). Upload bodies above `MAX_UPLOAD_BYTES` are rejected with `413 Payload Too Large`; invalid inputs return `422`.

ClinVar annotation uploads are validated as tab-separated files, counted, and stored in the configured S3-compatible bucket. The database stores their project association, filename, column format, valid entry count, and upload time.
