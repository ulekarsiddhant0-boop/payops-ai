# Run PayOps AI

## Local demo

Use Python 3.13 and Node 22.12 or newer. Run these commands from the repository root. On Windows, activate with `./.venv/Scripts/Activate.ps1` in place of the POSIX activation line.

```shell
python -m venv .venv
. .venv/bin/activate
python -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
npm --prefix frontend run build
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Open [the workspace](http://127.0.0.1:8000). The first launch applies versioned migrations and seeds both synthetic merchants. API documentation is at [the OpenAPI interface](http://127.0.0.1:8000/api/docs). Visit [readiness](http://127.0.0.1:8000/ready) to check the database and configured ledger mode. For hot reload, leave the API on port 8000 and run `npm --prefix frontend run dev`.

## Compose with Go Ledger Engine and PostgreSQL

```shell
python scripts/create_demo_env.py
docker compose up --build --wait
docker compose ps
```

The generator creates disposable, random, synthetic credentials in an ignored file on first run. The Compose database uses separate roles and databases for the two services. The Go image fetches the pinned upstream commit and applies its own schema migrations. The application automatically migrates and inserts demo rows. Only the PayOps interface binds to host loopback. The startup does require image and package downloads. Existing PostgreSQL volumes retain their initialized credentials. Keep the generated environment file alongside its volume.

For a manually managed database set `PAYOPS_DATABASE_URL` to a PostgreSQL DSN for a dedicated PayOps schema. Set the ledger URL and both ledger tokens through environment variables to configure integration and optional demo provisioning. `PAYOPS_AUTO_SEED=false` disables startup seeding. Use `python -m app.cli migrate` with `PYTHONPATH=backend`. To generate a 10,000-row dataset, choose a fresh database and run `python -m app.cli seed --count 10000` before startup.

## Hosted deployment boundary

This setup is for isolated synthetic review. Before shared access, integrate authenticated identities and enforce membership server-side, disable self-selected demo roles, configure TLS and secure cookies, define data retention and backups, and restrict the upstream service and provisioning token. In a TLS reverse proxy deployment set `PAYOPS_PUBLIC_ORIGIN` to the exact browser origin and set `PAYOPS_SECURE_COOKIE=true`. Check the upstream license before redistributing an image containing its binary.

Use `/health` for liveness and `/ready` for service dependencies. Requests return an `X-Request-ID`. Logs include method, route template, duration, status and request ID. Application and ledger migrations have separate owners. Recover from upstream timeouts by retrying reads or replaying a seed under the stable upstream keys. Re-run reconciliation after an approved correction.

## Verify the Go integration on a compatible host

The Go service needs a dedicated synthetic PostgreSQL database. From an upstream checkout at the pinned revision, apply migrations with `go run ./cmd/migrate` and start the API with `go run ./cmd/server`. Set `DATABASE_URL`, `LEDGER_ADDR`, `LEDGER_API_TOKEN` and `LEDGER_ADMIN_TOKEN` in that terminal. Use distinct disposable tokens and a loopback address.

In PayOps, set `PAYOPS_TEST_LEDGER_URL`, `PAYOPS_TEST_LEDGER_CLIENT_TOKEN` and `PAYOPS_TEST_LEDGER_ADMIN_TOKEN` for that test service. Run the two live-ledger tests from the repository root.

```shell
python -m pytest backend/tests/test_api.py -k 'live_go_ledger or with_real_ledger_evidence'
```

The tests check concurrent posting replay, both actual journal sides, retrieved investigation evidence, the approval and correction workflow, and the clean reconciliation rerun.
