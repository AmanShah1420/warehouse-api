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

## Other
- Health: `GET /health/` (no auth). `evaluation.json` lists the setup command and readiness path.
- Tests: `pytest` (46 tests: permission matrix, validation, conflicts, DB invariants, history maths, seed idempotency).
- Env: see `.env.example`. API reference and design: UI repo `DESIGN.md`.
