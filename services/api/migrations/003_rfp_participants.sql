-- No participant grants are inferred for historical RFP tickets.
CREATE TABLE IF NOT EXISTS rfp_participant (
    id uuid PRIMARY KEY,
    ticket_id uuid NOT NULL REFERENCES rfp_ticket(id),
    user_uuid uuid NOT NULL,
    department_id uuid NOT NULL REFERENCES access_department(id),
    CONSTRAINT uq_rfp_participant_user UNIQUE (ticket_id, user_uuid)
);
CREATE INDEX IF NOT EXISTS ix_rfp_participant_ticket_id ON rfp_participant (ticket_id);
CREATE INDEX IF NOT EXISTS ix_rfp_participant_user_uuid ON rfp_participant (user_uuid);

-- Existing approver records must be explicitly reauthorized.
ALTER TABLE rfp_department_approver
    ADD COLUMN IF NOT EXISTS access_department_id uuid REFERENCES access_department(id);
