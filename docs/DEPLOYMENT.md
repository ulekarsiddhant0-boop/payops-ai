# Run PayOps AI

## Interactive demo on Render

The root `render.yaml` provisions one Free Docker web service in Singapore. The image builds React with Vite and serves it from FastAPI on the same origin. The container binds to `0.0.0.0` on Render's `PORT` and uses `/ready` for its health check. The startup script uses Render's assigned HTTPS origin and a Blueprint-generated session secret.

1. Push the deployment revision to GitHub. In the Render Dashboard, choose **New → Blueprint** and select the repository and the branch containing `render.yaml`.
2. Review the plan for one Free web service, then deploy it from a Hobby workspace with no payment method. Render build and bandwidth quotas still apply. In the Blueprint settings, set **Auto Sync** to **No**. Use manual syncs and deploys to control when configuration changes take effect and Render rebuilds the image.
3. Open the service's assigned HTTPS URL after `/ready` is healthy. Check the workflow in a fresh browser using [the reviewer walkthrough](../README.md#reviewer-demo).

The interactive service seeds a SQLite template at startup and gives each browser a private in-memory workspace. New workspaces start as a synthetic analyst and can switch to synthetic approver for the approval and execution steps. **Restart demo** discards the current workspace and restores the initial records. Workspaces expire after 30 minutes. The service caps active workspaces at 48 and each workspace at 25 reconciliation runs and 12 investigations. The investigation provider runs locally in simulated mode and uses fixture evidence for ledger records. The Compose configuration supports live journal verification with the Go Ledger Engine.

Render Free spins down after 15 minutes without incoming traffic. A new request wakes the service, typically in about a minute. The workspace resets on service restart, redeploy, or spin-down. [Render Blueprint setup](https://render.com/docs/infrastructure-as-code) · [Render Free quotas](https://render.com/docs/free)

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

Open `http://127.0.0.1:8000` and check **Evaluation & health** for ledger coverage and evaluation results. On a fresh disposable stack, the following smoke test exercises a real journal read, an investigation, human approval, and a clean reconciliation rerun. It executes the synthetic settlement retry for `PAY-1043`, so start with a fresh fixture before running it again. Set `--url` to your loopback origin if you changed `PAYOPS_PORT`.

```shell
docker compose config --quiet
python scripts/compose_smoke.py
```

The `compose` job in [Verify PayOps AI](../.github/workflows/verify.yml) builds both images, runs the smoke test, and tears down its disposable stack.

For a manually managed database set `PAYOPS_DATABASE_URL` to a PostgreSQL DSN for a dedicated PayOps schema. Set the ledger URL and both ledger tokens through environment variables to configure integration and optional demo provisioning. `PAYOPS_AUTO_SEED=false` disables startup seeding. Use `python -m app.cli migrate` with `PYTHONPATH=backend`. To generate a 10,000-row dataset, choose a fresh database and run `python -m app.cli seed --count 10000` before startup.

## Shared synthetic preview

For a shared synthetic preview, prepare a disposable database locally with any reports and approved demonstration cases you want reviewers to inspect. Run the preview behind a TLS reverse proxy on that database. Set `PAYOPS_ACCESS_MODE=hosted_readonly`, `PAYOPS_PUBLIC_ORIGIN` to the exact HTTPS browser origin, `PAYOPS_SECURE_COOKIE=true`, and `PAYOPS_SESSION_KEY` to a persistent random secret of at least 32 bytes. The app creates a fixed Meridian Commerce viewer session and rejects investigation starts, role changes, and financial writes. Keep `PAYOPS_AI_PROVIDER=simulated` for the synthetic preview.

The API defaults to 120 requests per minute per client in hosted mode and 15 investigation starts per minute per client in local mode. The counters are per application process. Set `PAYOPS_HOSTED_REQUESTS_PER_MINUTE` and `PAYOPS_INVESTIGATIONS_PER_MINUTE` to tune the two limits. Configure the proxy to replace forwarded client headers, and trust forwarded addresses only from your proxy. For non-synthetic workspaces, add authenticated identities and enforce membership server-side.

Use `/health` for liveness and `/ready` for service dependencies. Requests return an `X-Request-ID`. Logs include method, route template, duration, status and request ID. Application and ledger migrations have separate owners. After an upstream outage, the local administrator can retry pending links with `POST /api/ledger/recover` in the local API docs using an administrator session. Startup also retries pending links when auto-seeding is enabled. Recovery replays the stable upstream keys. Rerun reconciliation after an approved correction.

## Verify the Go integration on a compatible host

The Go service needs a dedicated synthetic PostgreSQL database. From an upstream checkout at the pinned revision, apply migrations with `go run ./cmd/migrate` and start the API with `go run ./cmd/server`. Set `DATABASE_URL`, `LEDGER_ADDR`, `LEDGER_API_TOKEN` and `LEDGER_ADMIN_TOKEN` in that terminal. Use distinct disposable tokens and a loopback address.

In PayOps, set `PAYOPS_TEST_LEDGER_URL`, `PAYOPS_TEST_LEDGER_CLIENT_TOKEN` and `PAYOPS_TEST_LEDGER_ADMIN_TOKEN` for that test service. Run the three live-ledger tests from the repository root.

```shell
python -m pytest backend/tests/test_api.py -k 'live_go_ledger or with_real_ledger_evidence or lost_committed_go_response'
```

The tests check concurrent posting replay, both journal sides, coverage for 24 real links, recovery after a committed Go response is lost, and the investigation through clean reconciliation.
