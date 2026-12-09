# Scalability experiments — reproducibility

This guide covers the implemented dataset preparation and initial validation workflow on the `scalability` branch. See the [technical case study](../docs/scalability/case_study.pdf) for methodology and acceptance criteria. Application workload execution and post-workload verification are outside the current execution instructions.

## Environment and prerequisites

Reference environment: Intel Core i5-1235U, 16 GB RAM, WSL (8 GB RAM and 4 GB swap), PostgreSQL 16 with pgvector in Docker, Python >=3.12. Study storage budget: 150 GB dataset, with additional free space for working overhead. For integrated multinational runs, the planned allocations are 100 GB database and 50 GB attachment storage. Record the actual host, Docker/WSL limits, Python and dependency versions, database settings, Git commit and available disk capacity for each experimental run.

Run the following in Bash/WSL (from an appropriate parent directory for a fresh clone):

```bash
git clone https://github.com/elliottbache/compliance.git
cd compliance
git switch scalability
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[scalability]'
```

Install the OS libmagic runtime if not already present (Ubuntu/WSL: `sudo apt-get install libmagic1`). The scalability dependency group supplies generator dependencies declared in `pyproject.toml`. Docker must be running and host port 5433 available.

## One-time benchmark database setup

Use a dedicated database, never the application's existing database. The generator enforces driver, host, port, database name, restricted role, public schema, database designation and current Alembic heads. Start a new container only if one does not already exist. The named volume persists database contents across container restarts. The following uses the local administrator identity `postgres`:

```bash
export BENCHMARK_ADMIN_PASSWORD=benchmark_admin_password
export BENCHMARK_USER_PASSWORD=benchmark_user_password
POSTGRES_PASSWORD="$BENCHMARK_ADMIN_PASSWORD" docker run -d \
  --name compliance-benchmark-postgres \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD \
  -e POSTGRES_DB=compliance_benchmark \
  -p 127.0.0.1:5433:5432 \
  -v compliance_benchmark_pgdata:/var/lib/postgresql/data \
  pgvector/pgvector:0.8.6-pg16-bookworm
```

Wait for `docker exec compliance-benchmark-postgres pg_isready -U postgres -d compliance_benchmark` to report readiness before applying migrations. For an existing stopped container, use `docker start compliance-benchmark-postgres` instead of `docker run`.

Initialize the schema through the existing Alembic migrations with the administrator URL:

```bash
export BENCHMARK_ADMIN_URL="postgresql+psycopg2://postgres:${BENCHMARK_ADMIN_PASSWORD}@127.0.0.1:5433/compliance_benchmark"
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

For each shell running generator commands, set the example password (or the matching local password used in setup):

```bash
export BENCHMARK_USER_PASSWORD=benchmark_user_password
export BENCHMARK_DATABASE_URL="postgresql+psycopg2://compliance_benchmark:${BENCHMARK_USER_PASSWORD}@127.0.0.1:5433/compliance_benchmark"
```

Do not commit passwords or URLs containing real credentials. Generated application users have a shared test-only login password (`benchmark_user_password` in the current generator); never use these accounts in production.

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
