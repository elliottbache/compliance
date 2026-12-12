# Scalability experiments — reproducibility

**Guide version: 0.1.0 — 12 December 2026**

This guide covers dataset preparation, independent dataset validation and the Docker-based benchmark environment on the `scalability` branch. See the [technical case study](../docs/scalability/case_study.pdf) for methodology and acceptance criteria. The infrastructure connectivity checks below are not application performance measurements.

## Environment and prerequisites

Reference environment: Intel Core i5-1235U, 16 GB RAM, WSL (8 GB RAM and 4 GB swap), PostgreSQL 16 with pgvector in Docker, Python >=3.12. Study storage budget: 150 GB dataset, with additional free space for working overhead. For simulated-storage integrated multinational runs, the planned allocations are 100 GB database and 50 GB attachment storage; real-storage runs use experiment-specific allocations within the 150 GB budget. Record the actual host, Docker/WSL limits, Python and dependency versions, database settings, Git commit and available disk capacity for each experimental run.

Run the following in Bash/WSL (from an appropriate parent directory for a fresh clone):

```bash
git clone https://github.com/elliottbache/compliance.git
cd compliance
git switch scalability
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[scalability]'
```

Install the OS libmagic runtime if not already present (Ubuntu/WSL: `sudo apt-get install libmagic1`). The scalability dependency group supplies generator dependencies declared in `pyproject.toml`. Docker Engine with the Docker Compose v2 plugin (supporting `additional_contexts`, build targets and `up --wait`) must be running. Host port 5433 must be available for the standalone dataset generator database; port 8000 must be available for the benchmark API if its host port is published.

## Environment configuration

Create a local `scalability/.env` file (relative to the repository root). Retain existing credentials when reusing an initialized database. The example uses disposable local passwords; choose your own and keep the values consistent with PostgreSQL role provisioning. The example is compatible with both Bash and Docker Compose; use URL-safe alphanumeric passwords for this form.

```dotenv
BENCHMARK_DB=compliance_benchmark
BENCHMARK_ADMIN_USER=postgres
BENCHMARK_ADMIN_PASSWORD=benchmark_admin_password
BENCHMARK_DATABASE_URL=postgresql+psycopg2://compliance_benchmark:benchmark_user_password@127.0.0.1:5433/${BENCHMARK_DB}
BENCHMARK_API_DATABASE_URL=postgresql+psycopg2://benchmark_api:localApiPassword@postgres:5432/${BENCHMARK_DB}
BENCHMARK_VALIDATION_DATABASE_URL=postgresql+psycopg2://benchmark_validator:localValidatorPassword@postgres:5432/${BENCHMARK_DB}
```

Keep this file out of Git. The database name is configured once through `BENCHMARK_DB`; Compose maps it to `POSTGRES_DB` and exposes `BENCHMARK_DB` to Locust. The database marker `compliance-scalability-benchmark`, defined in `scalability/constants.py`, is an independent safety check. The generator retains its restricted role and fixed host/port checks.

For commands executed directly in WSL, load the trusted, shell-compatible `.env` into the environment from the repository root:

```bash
set -a
source scalability/.env
set +a
```

This exports both `BENCHMARK_DB` and `BENCHMARK_DATABASE_URL`, which the generator requires. Python does not automatically load this file. For Compose commands below, use `--env-file ../.env` from `scalability/load_testing/`; avoid conflicting values already exported in the shell, since they take precedence over the file during Compose interpolation.

## One-time benchmark database setup

Use a dedicated database, never the application's existing database. The generator enforces driver, host, port, database name, restricted role, public schema, database designation and current Alembic heads. Start a new container only if one does not already exist. The named volume persists database contents across container restarts. The following uses the example database and administrator names from the environment configuration. Use the same names consistently in the initialization SQL and subsequent role-provisioning commands. Changing initialization variables does not rename existing PostgreSQL databases or roles:

```bash
POSTGRES_PASSWORD="$BENCHMARK_ADMIN_PASSWORD" docker run -d \
  --name compliance-benchmark-postgres \
  -e POSTGRES_USER="$BENCHMARK_ADMIN_USER" \
  -e POSTGRES_PASSWORD \
  -e POSTGRES_DB="$BENCHMARK_DB" \
  -p 127.0.0.1:5433:5432 \
  -v compliance_benchmark_pgdata:/var/lib/postgresql/data \
  pgvector/pgvector:0.8.6-pg16-bookworm
```

Wait for `docker exec compliance-benchmark-postgres pg_isready -U postgres -d compliance_benchmark` to report readiness before applying migrations. For an existing stopped container, use `docker start compliance-benchmark-postgres` instead of `docker run`.

Initialize the schema through the existing Alembic migrations with the administrator URL:

```bash
export BENCHMARK_ADMIN_URL="postgresql+psycopg2://${BENCHMARK_ADMIN_USER}:${BENCHMARK_ADMIN_PASSWORD}@127.0.0.1:5433/${BENCHMARK_DB}"
APP_ENV=development AI_MODE=mock DATABASE_URL="$BENCHMARK_ADMIN_URL" \
  alembic -c backend/alembic.ini upgrade head
```

Confirm that the migrations initialize the vector extension on a fresh instance. If they do not, check the repository setup instructions for extension provisioning before retrying. Do not use ORM `create_all()` as a replacement for migrations.

Create the restricted generator role, mark the database and grant access after migrations. Run the SQL below once on a **fresh** instance. Do not rerun `CREATE ROLE` if the role already exists. Prefer maintained repository setup scripts if present. The password below is the disposable local example; edit consistently if changed.

```bash
docker exec -i compliance-benchmark-postgres psql -U postgres \
  -d compliance_benchmark -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
CREATE ROLE compliance_benchmark LOGIN PASSWORD 'benchmark_user_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
COMMENT ON DATABASE compliance_benchmark IS 'compliance-scalability-benchmark';
GRANT CONNECT ON DATABASE compliance_benchmark TO compliance_benchmark;
GRANT USAGE ON SCHEMA public TO compliance_benchmark;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA public TO compliance_benchmark;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO compliance_benchmark;
GRANT TRUNCATE ON TABLE
  public.clients, public.sites, public.users, public.certifiers,
  public.regulations, public.rules, public.certifications, public.findings,
  public.attachments, public.finding_attachments, public.audit_events,
  public.rag_documents, public.rag_clauses, public.rag_clause_embeddings
TO compliance_benchmark;
COMMIT;
SQL
```

If the existing benchmark role already has the original read, insert and sequence grants, apply only the additional cleanup grant. If `grant_cleanup.sql` exists in the repository root, use:

```bash
docker exec -i compliance-benchmark-postgres psql -U postgres \
  -d compliance_benchmark -v ON_ERROR_STOP=1 < grant_cleanup.sql
```

If the cleanup script is absent, execute only the `GRANT TRUNCATE` statement from the fresh-instance SQL block above as the administrator.

The generator role is intentionally not an administrator or a general application runtime role; it has no UPDATE/DELETE table grants or schema modification grants. Application runtime credentials must be configured separately from the generator role. Do not use administrator credentials for routine application workload execution.

For each shell running generator commands, load `scalability/.env` as described above. Ensure the password in `BENCHMARK_DATABASE_URL` matches the generator role configured in PostgreSQL.

Do not commit passwords or URLs containing real credentials. Generated application users have a shared test-only login password (`benchmark_user_password` in the current generator); never use these accounts in production.

## Attachment storage configuration

Select the attachment storage mode and dataset populations according to the benchmark requirements defined in the [technical case study](../docs/scalability/case_study.pdf).

Before generating a dataset, verify that sufficient disk capacity is available for the selected configuration, expected uploads and working storage overhead.

## Configuration and dataset preparation

Configuration files in `scalability/configs/`:

| File | Purpose | Status |
|---|---|---|
| `development.yaml` | Small functional-validation dataset, 15,202 database rows | Generated and validated |
| `medium.yaml` | Full medium-business target, 3,334,563 rows | Generated and validated |
| `large.yaml` | Full large-business database target; simulated attachments | Not yet run |
| `multinational.yaml` | Full theoretical multinational target, reference only | Exceeds laptop allocation; do not generate unchanged |

YAML files define dataset name, stage, reference date, database seed, attachment seed, explicit counts, batch size, storage mode, limits and output directory. Default shipped output root: `scalability/dataset_generator/output`. The medium reproduction uses reference date `2026-01-01`, database seed `42`, attachment seed `43`, batch size `10000`, simulated storage. Keep seeds and configuration unchanged for comparable baselines. Do not equate seed reproducibility with physical byte identity or identical concurrent executions.

Inspect configuration and preliminary sizing without writing anything:

```bash
python -m scalability.dataset_generator --config scalability/configs/medium.yaml
```

Run generator tests (the existing project pytest settings may otherwise enforce backend coverage):

```bash
python -m pytest -o addopts="" scalability/tests -q
```

**Preserve an existing validated baseline.** The following generation/cleanup sequence is for a fresh installation or an intentional reset; do not run it against an existing validated dataset unless you intend to replace it. To check an unchanged existing medium dataset, use the validation command below.

Stop the application and any other generator or benchmark clients before changing the dataset. On a freshly initialized empty database with no dataset-specific output, generate a small development dataset:

```bash
python -m scalability.dataset_generator \
  --config scalability/configs/development.yaml --generate
```

Generation creates or reuses the attachment references, populates tables, independently validates them and writes reports, figures and manifest. Successful generation requires both a valid report and a final manifest; no `.generation_incomplete` marker should remain. If the run fails, preserve diagnostics and clean before retrying; no automatic resume. Existing reference files must match the configured attachment seed and supported catalogue version. Do not remove references while a dataset or experimental result depends on them.

After preserving required evidence, clean the development dataset:

```bash
python -m scalability.dataset_generator --clean
```

Review the printed target database and output directory, then type `CLEAN`. Cleanup affects **all 14 managed database tables**, resets their owned sequences, and removes the entire `datasets/` subdirectory of the resolved output root. It preserves schema, indexes, extensions, Alembic state and the shared `attachments/` directory. It does not erase the Docker volume. With no `--config`, cleanup reads all YAML configurations and requires a common output directory; if they differ, specify the appropriate config explicitly. Specifying a config selects the filesystem output root, not a subset of database rows or tables. Use an exclusively controlled benchmark database.

Generate the full medium dataset:

```bash
python -m scalability.dataset_generator \
  --config scalability/configs/medium.yaml --generate
```

Revalidate existing data and regenerate figures without regenerating the dataset:

```bash
python -m scalability.dataset_generator \
  --config scalability/configs/medium.yaml --validate
```

Revalidation writes the validation report and figures but preserves the initial dataset manifest. It is intended for an unchanged initial dataset, not for verifying expected modifications after a load test.

## Outputs and acceptance

```text
scalability/dataset_generator/output/
  attachments/                 # reusable 160 reference files + catalogue.json
  datasets/
    medium/
      dataset_manifest.json
      validation_report.json
      attachment_manifest.json
      attachment_mapping.npy
      figures/
```

The generated output is excluded from Git. Archive manifests, configuration and relevant evidence outside the managed `datasets/` subtree before cleanup. Retain matching catalogue and attachment mapping artifacts where exact file identity is needed. The report should show `valid: true`, no errors, and all configured populations. Investigate statistical warnings rather than suppressing them. On the recorded medium run (9 December 2026), all 14 tables matched expected counts, with zero errors and warnings. Database size was 763.444247 MB; shared reference size 2,501.049842 MB; reported physical total 3,265.255672 MB; logical attachment volume 3.449166 TB. These are comparison measurements, not hard assertions that every installation must reproduce identical disk usage. The reported total excludes WAL, temporary files and other Docker/WSL overhead. Preserve validated baseline datasets unless a reset is required.

Simulated mode retains metadata and mappings but creates no individually persisted attachment copies. Real mode creates independent physical files and requires substantially more storage. Do not switch a full medium or large configuration to real mode without checking the allocation. The initial size checks are estimates; inspect available space on both the output filesystem and Docker/WSL storage, accounting for WAL and temporary overhead. The full multinational reference config deliberately exceeds the laptop budget and must be replaced with a validated experiment-specific configuration before use.

## Docker-based benchmark environment

The benchmark deployment uses `scalability/load_testing/docker-compose.yaml` and `scalability/load_testing/Dockerfile`. The Compose project is named `compliance-benchmark`. It reuses the independently generated PostgreSQL dataset; generation runs separately in WSL.

### Services and storage

| Service | Image / build target | Purpose |
|---|---|---|
| `postgres` | `pgvector/pgvector:0.8.6-pg16-bookworm` | Dedicated benchmark database |
| `api` | Dockerfile target `api`, based on `python:3.12.16-slim` | Compliance FastAPI application (`APP_ENV=development`, `AI_MODE=mock`) |
| `locust` | Dockerfile target `locust`, based on `locustio/locust:2.47.0` | Independent HTTP load generator and database validator |

Compose starts the API after PostgreSQL passes its health check, and Locust after the API passes its liveness check. All services share the Compose network. Locust belongs to the `load-test` Compose profile, so ordinary `up` does not start it. The API connects to `postgres:5432`; Locust connects to the API at `http://api:8000` and independently connects to `postgres:5432` for validation. A published PostgreSQL port is not necessary for these connections. If host-side access is required, use `127.0.0.1:5433:5432` rather than `5433:5432`, which publishes on all host interfaces. The API host port is bound to `127.0.0.1:8000`.

| Storage | Container path | Persistence / access |
|---|---|---|
| External named volume `compliance_benchmark_pgdata` | PostgreSQL: `/var/lib/postgresql/data` | Existing database, reused across containers |
| `scalability/dataset_generator/output/attachments/` | API: `/workspace/scalability/reference_attachments` | Read-only reference files |
| `scalability/dataset_generator/` | Locust: `/workspace/scalability/dataset_generator` | Read-only generator source and dataset artifacts |
| `scalability/constants.py` | Locust: `/workspace/scalability/constants.py` | Read-only shared database marker |
| `scalability/load_testing/` | Locust: `/workspace/scalability/load_testing` | Read-only source mount |
| `scalability/load_testing/output/` | Locust: `/workspace/scalability/load_testing/output` | Writable host directory for results and logs |

The API image contains copied backend source and migrations under `/workspace/backend/`. Locust uses `/workspace/scalability/load_testing` as its working directory and `/workspace` as `PYTHONPATH`. The reference file mount is not the API's permanent attachment storage and does not by itself enable attachment downloads. A declared named volume that is not mounted by any service provides no application storage. The infrastructure checks in this section exercise neither attachment persistence nor simulated application-side storage.

### Reuse the generated database safely

Run the following commands in Bash/WSL from `scalability/load_testing/` (from the repository root, `cd scalability/load_testing`). Complete dataset preparation before starting the load-testing stack.

```bash
docker volume inspect compliance_benchmark_pgdata
docker ps -a --filter volume=compliance_benchmark_pgdata
```

The external volume must already exist. Never run two PostgreSQL servers against the same physical data directory. If the standalone generator container `compliance-benchmark-postgres` is running, stop it cleanly before starting the Compose-managed database:

```bash
docker stop compliance-benchmark-postgres
```

Do not remove the volume or regenerate the dataset merely to switch deployment modes. Preserve the existing dataset manifest and reference files. Stop any other benchmark clients before changing or restoring the database.

Validate the Compose configuration and start only PostgreSQL:

```bash
docker compose --env-file ../.env config --quiet
docker compose --env-file ../.env up -d --wait postgres
```

The first command should produce no output on success. The second waits for the database health check. Verify the database designation, a preliminary dataset count and the existence of the two runtime roles (the SQL examples use the default configured database and administrator names):

```bash
docker compose --env-file ../.env exec postgres \
  psql -U postgres -d compliance_benchmark -v ON_ERROR_STOP=1 \
  -c "SELECT current_database(), shobj_description(oid, 'pg_database')
      FROM pg_database WHERE datname = current_database();" \
  -c "SELECT COUNT(*) FROM public.clients;" \
  -c "SELECT rolname FROM pg_roles
      WHERE rolname IN ('benchmark_api', 'benchmark_validator');"
```

For the validated medium baseline, expect database `compliance_benchmark`, marker `compliance-scalability-benchmark`, and 2,250 clients. The role query returns no rows before provisioning on a fresh instance, and both roles after provisioning. This is a preliminary check, not full dataset identity or integrity verification.

### One-time runtime role provisioning

The API and Locust use separate database credentials. Do not use the generator or administrator role as the application runtime role. The following grants apply to existing objects in the `public` schema; rerun the appropriate grants if schema changes introduce new objects.

| Role | Table privileges granted | Sequence privileges granted |
|---|---|---|
| `compliance_benchmark` | SELECT, INSERT, TRUNCATE (managed tables only for TRUNCATE) | USAGE, SELECT, UPDATE |
| `benchmark_api` | SELECT, INSERT, UPDATE, DELETE | USAGE, SELECT |
| `benchmark_validator` | SELECT | None |

These roles are non-superusers and are not granted schema modification privileges. The API grants are deliberately broad for this controlled benchmark, not a production authorization policy.

If both runtime roles are absent, open an interactive session:

```bash
docker compose --env-file ../.env exec postgres \
  psql -U postgres -d compliance_benchmark -v ON_ERROR_STOP=1
```

Run the following SQL once, after migrations have created the tables. If roles already exist, do not repeat `CREATE ROLE`; inspect their privileges and apply only missing grants.

```sql
BEGIN;
CREATE ROLE benchmark_api LOGIN
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE benchmark_validator LOGIN
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT CONNECT ON DATABASE compliance_benchmark
    TO benchmark_api, benchmark_validator;
GRANT USAGE ON SCHEMA public TO benchmark_api, benchmark_validator;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public
    TO benchmark_api;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO benchmark_api;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO benchmark_validator;
COMMIT;
```

In the same `psql` session, execute the following commands separately and enter the matching passwords from `scalability/.env` when prompted:

```text
\password benchmark_api
\password benchmark_validator
\q
```

This changes role passwords without placing plaintext passwords in SQL command history. Role provisioning does not modify existing dataset records.

### Build and start the benchmark containers

From `scalability/load_testing/`:

```bash
docker compose --env-file ../.env up -d --build --wait api
docker compose --env-file ../.env build locust
```

The first command builds and starts the API and its PostgreSQL dependency, waiting for health checks. The second builds the Locust image without starting a load test. For routine infrastructure startup after images have been built and roles provisioned, use:

```bash
docker compose --env-file ../.env up -d --wait
```

Use `--build` when changing the API image or its copied backend code, or build the relevant service explicitly. Locust source changes are visible through bind mounts and do not require rebuilding; changes to its Dockerfile or installed dependencies do. Inspect service status with `docker compose --env-file ../.env ps`.

### Verify connectivity and dataset access

Run a one-off Locust container using Python rather than the Locust CLI. This verifies HTTP liveness, independent database connectivity and the mounted shared constant and manifest without submitting benchmark requests:

```bash
docker compose --env-file ../.env run --rm --no-deps \
  --entrypoint python locust -c '
import os
import urllib.request
from pathlib import Path
from sqlalchemy import create_engine, text
from scalability.constants import DATABASE_MARKER

with urllib.request.urlopen("http://api:8000/health/live", timeout=5) as response:
    print("API status:", response.status)

engine = create_engine(os.environ["DATABASE_URL"])
try:
    with engine.connect() as conn:
        print("Database:", conn.execute(text("SELECT current_database()")).scalar())
        print("User:", conn.execute(text("SELECT current_user")).scalar())
        print("Clients:", conn.execute(text("SELECT COUNT(*) FROM public.clients")).scalar())
finally:
    engine.dispose()

print("Configured database:", os.environ["BENCHMARK_DB"])
print("DATABASE_MARKER:", DATABASE_MARKER)
manifest = Path("/workspace/scalability/dataset_generator/output/datasets/medium/dataset_manifest.json")
print("Manifest accessible:", manifest.is_file())
'
```

Expected output for the medium baseline:

```text
API status: 200
Database: compliance_benchmark
User: benchmark_validator
Clients: 2250
Configured database: compliance_benchmark
DATABASE_MARKER: compliance-scalability-benchmark
Manifest accessible: True
```

Independently verify the configured connection inside the running API container:

```bash
docker compose --env-file ../.env exec -T api python -c '
import os
from sqlalchemy import create_engine, text

engine = create_engine(os.environ["DATABASE_URL"])
try:
    with engine.connect() as conn:
        print("Database:", conn.execute(text("SELECT current_database()")).scalar())
        print("User:", conn.execute(text("SELECT current_user")).scalar())
        print("Clients:", conn.execute(text("SELECT COUNT(*) FROM public.clients")).scalar())
finally:
    engine.dispose()
'
```

Expected output:

```text
Database: compliance_benchmark
User: benchmark_api
Clients: 2250
```

The initial deployment on 12 December 2026 passed Compose configuration validation, PostgreSQL and API health checks, Locust image build, both database connectivity checks, Locust-to-API liveness, shared constant import and manifest accessibility. The combined smoke-check command above groups these checks and uses the centralized database-name configuration. A liveness response and a direct connection using the API container's environment are not proof that the backend's database-access code works through a database-backed HTTP endpoint. These checks do not replace the required full table-count and workload correctness checks.

### Run Locust independently

The Locust service defines `LOCUST_HOST=http://api:8000`, `LOCUST_HEADLESS=true` and `LOCUST_CSV_FULL_HISTORY=true`. Explicitly targeting the service with `docker compose run --rm locust` activates its profile without starting Locust during ordinary infrastructure startup. Pass native Locust arguments after the service name; use `--build` before the service name only when a rebuild is needed. The service uses the official Locust image entrypoint.

For a completed isolated sustained list-browsing locustfile, the invocation takes the following form (benchmark invocation syntax, not a verified workload execution):

```bash
mkdir -p output
docker compose --env-file ../.env run --rm locust \
  -f locustfiles/isolated_sustained.py \
  --tags list_browsing \
  --csv output/medium_sustained_001 \
  --logfile output/medium_sustained_001.log
```

Use a unique output prefix for each independent run. The locustfile and tags select the experimental procedure and workload, and the dataset manifest identifies the business size. The native CLI options alone do not establish the prescribed open-loop scheduling, stabilization or acceptance criteria. A successful infrastructure startup is not a successful load test.

### Stop the environment and preserve evidence

```bash
docker compose --env-file ../.env down
```

This stops and removes the Compose containers and network. The external PostgreSQL volume, host-mounted reference artifacts and host-mounted results persist. Persistence is not restoration: changes made by a workload also persist. Preserve run evidence and restore the appropriate initial dataset before an independent experiment that requires it.

To return to the standalone WSL generation workflow, first stop the Compose-managed database as above and ensure no other container is using the PostgreSQL volume. Then start the existing standalone `compliance-benchmark-postgres` container, which publishes port 5433 on localhost, and load `scalability/.env` from the repository root. Do not run generation or cleanup while a benchmark is in progress.
