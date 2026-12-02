-- Apply once to the API's PostgreSQL database before enabling access routes.
-- Existing identities and operational records are deliberately not assigned.
CREATE TABLE IF NOT EXISTS access_role (
    id uuid PRIMARY KEY,
    code varchar(64) NOT NULL UNIQUE,
    name varchar(150) NOT NULL,
    rank integer NOT NULL CHECK (rank BETWEEN 1 AND 3)
);

CREATE TABLE IF NOT EXISTS access_department (
    id uuid PRIMARY KEY,
    code varchar(64) NOT NULL UNIQUE,
    name varchar(150) NOT NULL
);

CREATE TABLE IF NOT EXISTS access_user_assignment (
    id uuid PRIMARY KEY,
    user_uuid uuid NOT NULL UNIQUE,
    role_id uuid NOT NULL REFERENCES access_role(id),
    department_id uuid NOT NULL REFERENCES access_department(id)
);
CREATE INDEX IF NOT EXISTS ix_access_user_assignment_user_uuid
    ON access_user_assignment (user_uuid);

CREATE TABLE IF NOT EXISTS access_internal_report (
    id uuid PRIMARY KEY,
    department_id uuid NOT NULL REFERENCES access_department(id),
    title varchar(255) NOT NULL,
    body text NOT NULL,
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL,
    seed_key varchar(100) UNIQUE
);
CREATE INDEX IF NOT EXISTS ix_access_internal_report_department_id
    ON access_internal_report (department_id);
CREATE INDEX IF NOT EXISTS ix_access_internal_report_created_by
    ON access_internal_report (created_by);
