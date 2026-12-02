# services/api

Servicio FastAPI para analizar CSVs de incidencias de Brasaland y exportar el ultimo resultado generado.

## Requisitos

- Python 3.11+

## Instalacion

```bash
cd services/api
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

## Ejecucion

```bash
cd services/api
uvicorn app.main:app --reload
```

## Endpoints

### Incidents
- POST /api/incidents/analyze
- GET /api/incidents/results/export

### Authentication
- POST /auth/login - User login
- POST /auth/register - Public registration request; the account remains inactive
- GET /auth/me - Current user, profile, role and department assignment
- GET/POST /users - Administrator-only user management
- PATCH /users/{id}/assignment - Administrator-only independent assignment

### Roles and departmental reports

- Admin: `GET/POST /roles`, `GET/PUT /roles/{id}`, and the equivalent
  `/departments` endpoints.
- `GET/POST /internal-reports`, `GET/PUT/DELETE /internal-reports/{id}`.
  Employee reads/creates within their department; Supervisor also updates;
  Admin can access all departments and delete.
- Incident and supplier endpoints enforce department scope. Historical records
  without a department remain unassigned and are inaccessible by ID to
  non-admins. Incident CSV exports are isolated by user and department.
- Admin assigns explicit locations through `GET/PUT /users/{id}/locations`.
  Inventory requires a location grant even for Admin, scopes movements and
  stock to a department, and limits shared-catalog creation to Admin. Admin
  can select a department or inspect unassigned historical movements; historical
  movements are never included in a department's stock without reconciliation.
- RFP tickets require explicit participants, including Admin. Admin manages
  participants through `GET /rfp-requests/{id}/participants` and
  `PUT/DELETE /rfp-requests/{id}/participants/{user_id}`. A participant grant
  is tied to the user's department at the time of assignment. Generating and
  starting approval require Supervisor or Admin. Department and CEO approvers
  also require explicit Admin authorization via `POST /rfp-requests/approvers`;
  Admin status alone does not grant CEO approval.

The JWT `sub` remains the TinyDB document ID. The API resolves the stable user
UUID and current role/department assignment from PostgreSQL on each authenticated HTTP request;
the JWT role claim is not used for these permissions. Existing accounts without
an assignment retain their identity and profile but receive no departmental
access to the endpoints covered by this stage. A public registration request
cannot choose a role or department and cannot log in until an Admin assigns
both and explicitly activates it.

Inventory, RFP, agent, knowledge and chat-session HTTP endpoints reject accounts
without a valid assignment. RFP event subscriptions recheck the JWT and current
assignment and filter events by participation. The agent delegates the user's
JWT to MCP, which forwards it to the API rather than using a service account.
Agent HTTP conversations are scoped to the current assignment and rechecked
before returning. Chat WebSocket sessions recheck access and cancel active
generation on revocation. Chats created before assignment scoping cannot be
reopened without an explicit historical reconciliation.
RFP background jobs revalidate the initiating JWT, assignment, role and
participation before processing and before each API-managed database commit.
This does not interrupt an already-running pipeline or verify its internal
checkpoints and side effects; those remain unverified and may continue after
access is revoked.

### Migration and demo data

Back up the target PostgreSQL database before applying
`migrations/001_access.sql`, `migrations/002_inventory_scope.sql`, and then
`migrations/003_rfp_participants.sql` with
the database owner's approved migration procedure. The second migration
requires the existing inventory tables and leaves historical movements without
a department. The third requires the existing RFP tables, leaves historical
RFPs without participants and requires old approver grants to be explicitly
reauthorized. The existing application startup also creates missing SQLModel tables;
`create_all` is not a migration mechanism for existing columns. The migration
scripts have been exercised against isolated PostgreSQL databases; the access
migration was also exercised against SQLite. The RFP migration has not been
applied to the user's development database.
With `TEST_DATABASE_URL` pointing to an isolated PostgreSQL database, run
`uv run --no-sync python -m pytest -q tests/test_access_models.py` from
`services/api` to verify the migration, seed, assignment constraints and
department-scoped HTTP access.
The PostgreSQL tests create a transaction-scoped schema and roll it back.

For an **isolated development/test database only**, configure `DATABASE_URL`,
`SUPPLIERS_DB_PATH`, `BRASALAND_ENV`, `BRASALAND_DEMO_SEED=1`, and a private
`BRASALAND_DEMO_PASSWORD`, then run:

```bash
cd services/api
uv run --no-sync python -m scripts.seed_access_demo
```

The seed adds the briefing's roles, departments, five demo identities and two
reports; existing non-demo accounts are never promoted. A partial failure
between TinyDB and PostgreSQL may leave an inactive or unassigned demo identity;
rerun only against the same isolated stores and review reported conflicts.
TinyDB user UUIDs cannot have a database-level foreign key from PostgreSQL.

**CTO decision required for production bootstrap:** propose a two-person,
audited, out-of-band assignment of an existing verified TinyDB UUID to Admin
and an explicitly selected department, after backup and identity review. Do not
enable demo seeds in production or promote a registration automatically.
The user authorized the site, RFP and CEO rules described above, but production
bootstrap still requires CTO approval. RFP pipeline revocation and end-to-end
validation remain incomplete; do not deploy this stage as a complete RBAC
security boundary.

### Password Recovery
- POST /auth/forgot-password - Request password reset (sends email via Resend)
- POST /auth/reset-password - Reset password using token from email
- POST /auth/change-password - Change password (requires authentication)

## Environment Variables

See `.env.example` for all required environment variables. Key variables:

- `SECRET_KEY` - JWT secret for access tokens
- `PASSWORD_RESET_SECRET_KEY` - JWT secret for reset tokens (different from SECRET_KEY)
- `RESEND_API_KEY` - API key for Resend email service
- `RESEND_FROM_EMAIL` - Sender email (must be verified in Resend)
- `FRONTEND_URL` - Frontend URL for password reset links
- `AUTH_DEBUG_RESET_LINKS` - Development-only opt-in to return reset links in responses

## Password Policy

- Minimum 6 characters
- At least 1 uppercase letter
- At least 1 digit
