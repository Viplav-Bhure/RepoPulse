# RepoPulse

An AI-powered repository intelligence platform that analyzes public GitHub repositories using source-code metrics, static analysis, Git history, machine learning, and evidence-grounded LLM explanations.

See [`docs/`](docs/) for full product and architecture documentation.

Status: Phase 2 - Analysis Core complete (v0.2 tagged 2026-12-16, commit 1c7c63f)

On `docker compose up`, the one-shot `migrate` service applies Alembic
migrations after PostgreSQL is healthy and before the backend starts.
The analysis runner uses one worker process and a low-concurrency configuration;
`MAX_CONCURRENT_ANALYSES` defaults to 2.

## Phase 2 API

For a signed-in repository owner, Phase 2 provides:

- `POST /repositories/{id}/analyze` - start an analysis
- `GET /repositories/{id}/analysis` - poll run status and stage
- `GET /repositories/{id}/files` - list files from the latest completed run
- `GET /files/{id}/findings` - list findings for a file from a completed run

The backend verifies ownership for repository, file, finding, and analysis
resources. Another user's resource is returned as 404. A signed-in owner can
read only repositories and analysis results owned by that account.

## Analysis settings

The backend supports these Phase 2 settings:

- `MAX_REPO_SIZE_MB=50`
- `MAX_SOURCE_FILES=1000`
- `ANALYSIS_TIMEOUT_SECONDS=300`
- `MAX_CONCURRENT_ANALYSES=2`
- `CLONE_TIMEOUT_SECONDS=120`
- `STATIC_COMPLEXITY_THRESHOLD=10`
- `STATIC_FUNCTION_LOC_THRESHOLD=50`
- `STATIC_FILE_LOC_THRESHOLD=500`
- `STATIC_IMPORTS_THRESHOLD=20`
- `MAX_SOURCE_FILE_SIZE_BYTES=1048576`
- `TEMP_CLONE_DIR` - optional absolute path; defaults to
  `<system temp>/repopulse-clones`

## Running the backend tests

Use a throwaway PostgreSQL 17 container, never the Compose database:

```powershell
docker run --rm -d --name repopulse-test-pg -e POSTGRES_DB=repopulse_test -e POSTGRES_USER=repopulse_test -e POSTGRES_PASSWORD=<throwaway> -p 127.0.0.1:55432:5432 postgres:17
```

Wait for `pg_isready`, then set `TEST_DATABASE_URL` to
`postgresql+psycopg://repopulse_test:<throwaway>@127.0.0.1:55432/repopulse_test`
and `REQUIRE_TEST_DATABASE=1` for the current process. From `backend`, run:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Stop the container with `docker stop repopulse-test-pg`, clear both variables,
and verify with `docker ps`.
