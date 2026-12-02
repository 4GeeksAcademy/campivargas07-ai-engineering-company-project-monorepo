-- Apply after 001_access.sql; historical movements remain unassigned.
CREATE TABLE IF NOT EXISTS access_user_location (
    id uuid PRIMARY KEY,
    user_uuid uuid NOT NULL,
    local_id varchar(50) NOT NULL,
    CONSTRAINT uq_access_user_location UNIQUE (user_uuid, local_id)
);
CREATE INDEX IF NOT EXISTS ix_access_user_location_user_uuid
    ON access_user_location (user_uuid);

ALTER TABLE ingredient_entry ADD COLUMN IF NOT EXISTS department_id uuid REFERENCES access_department(id);
ALTER TABLE ingredient_exit ADD COLUMN IF NOT EXISTS department_id uuid REFERENCES access_department(id);
CREATE INDEX IF NOT EXISTS ix_ingredient_entry_department_id ON ingredient_entry (department_id);
CREATE INDEX IF NOT EXISTS ix_ingredient_exit_department_id ON ingredient_exit (department_id);
