# Warehouse API (Django REST Framework)

Backend for the warehouse management take-home. [API repository](https://github.com/AmanShah1420/warehouse-api) · [UI repository and primary documentation](https://github.com/AmanShah1420/warehouse-ui) ([README](https://github.com/AmanShah1420/warehouse-ui/blob/main/README.md), [DESIGN](https://github.com/AmanShah1420/warehouse-ui/blob/main/DESIGN.md), [AI_USAGE](https://github.com/AmanShah1420/warehouse-ui/blob/main/AI_USAGE.md)).

- **Python 3.11+** (developed on 3.11), Django 5.2, DRF 3.15+
- Local DB: **SQLite** at `SQLITE_PATH` (default `./db.sqlite3`). Hosted: set `DATABASE_URL` (Postgres). That is the only material difference; the schema and constraints are identical.

## Setup
```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export SQLITE_PATH=./db.sqlite3
export EVAL_ADMIN_PASSWORD=... EVAL_AUDITOR_PASSWORD=... EVAL_TECHNICIAN_PASSWORD=...   # your own disposable values
python manage.py migrate --noinput
python manage.py seed_demo           # idempotent: accounts + 25 locations + shuttle + 8 days of sample history
python manage.py runserver 127.0.0.1:8000 --noreload
```
`seed_demo` reads `EVAL_{ADMIN,AUDITOR,TECHNICIAN}_{USERNAME,PASSWORD}` (usernames default to `demo_admin`, `demo_auditor`, `demo_technician`). An account whose password is unset is skipped; no default password exists. Re-running updates demo accounts, never duplicates them, never touches other users, and leaves existing demo history alone. Sample pallets use the `DEMO-` number prefix and a fixed RNG seed, replayed relative to the seed date.

Optional destructive reset (demo pallets only, requires the exact DB path): `python manage.py reset_demo --confirm-db "$SQLITE_PATH"`.

`seed_demo` prepares the app's admin role. Django's `createsuperuser` sets Django staff/superuser flags but does not automatically change this application's `role` field; do not rely on it alone to grant API administration access.

## Hosted deployment
Live API: [warehouse-api-amanshah1420.onrender.com](https://warehouse-api-amanshah1420.onrender.com/) · [readiness](https://warehouse-api-amanshah1420.onrender.com/health/) · [UI/login](https://warehouse-ui-amanshah1420.vercel.app/). The API runs on Render Free in Singapore with persistent Neon Free PostgreSQL in Singapore; no payment card, Docker container or paid hosting was used. Public health, all three demo logins, map/history/shuttle data and backend permission restrictions were verified on December 1, 2026.

`render.yaml` describes the equivalent Free native Python web service. The current service was imported using its public Git repository URL, so after API changes are pushed, use **Manual Deploy → Deploy latest commit** in Render. The build command is `bash build.sh`, the start command is `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT`, and the health-check path is `/health/`. `.python-version` selects the latest supported Python 3.11 patch. Free cold starts and provider quotas apply; PostgreSQL data is independent of the web service's ephemeral disk.

Provide a persistent PostgreSQL `DATABASE_URL` (for example, a Neon Free project), a private `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=0`, `DJANGO_SECURE_PROXY=1`, the API hostname in `DJANGO_ALLOWED_HOSTS`, and the UI's HTTPS origin in `CORS_ALLOWED_ORIGINS`. Supply all three `EVAL_*_PASSWORD` variables with different disposable 12–128-character passwords without whitespace; the blueprint sets the hosted `demo_*` usernames. Do not commit these values. The build refuses a missing/non-PostgreSQL database URL or missing credentials, then installs requirements, applies migrations, and seeds demo data idempotently. Free-service cold starts must be documented after deployment.

## Stock contention
Transactions and database constraints keep pallet/movement changes atomic. PostgreSQL uses row locks; SQLite uses a one-second lock timeout and up to four attempts of the whole stock transaction (25/50/100 ms backoff). Expected location/pallet conflicts return 409; a persistent SQLite lock returns a structured 503 (`warehouse_busy`, `Retry-After: 1`). Unrelated database errors are not swallowed. Login timestamps are updated after successful authentication.

## Other
- Health: `GET /health/` (no auth). `evaluation.json` lists the setup command and readiness path.
- Tests: `pytest` (56 tests: permissions, validation, conflicts, DB invariants, history, sessions, last login, seed idempotency, overlapping writes, rollback and lock exhaustion). Concurrent API tests use separate threads/connections and transactional test databases.
- Env: see `.env.example`. API reference and design: UI repo `DESIGN.md`.
