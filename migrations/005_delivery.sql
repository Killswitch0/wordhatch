CREATE TABLE delivery (
    id INTEGER PRIMARY KEY,
    operation_uuid TEXT NOT NULL UNIQUE,
    draft_id INTEGER NOT NULL REFERENCES draft(id),
    revision INTEGER NOT NULL,
    source TEXT NOT NULL,
    group_id TEXT NOT NULL,
    snapshot_json TEXT NOT NULL CHECK (json_valid(snapshot_json)),
    state TEXT NOT NULL CHECK (state IN ('ready','sending','uncertain','confirmed','rejected','cancelled')),
    remote_note_id TEXT,
    created_at TEXT NOT NULL,
    confirmed_at TEXT,
    attempts_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(attempts_json)),
    UNIQUE (draft_id, revision),
    CHECK ((state = 'confirmed' AND remote_note_id IS NOT NULL AND confirmed_at IS NOT NULL)
           OR (state != 'confirmed' AND remote_note_id IS NULL AND confirmed_at IS NULL))
);
CREATE UNIQUE INDEX protected_delivery ON delivery(draft_id)
WHERE state IN ('ready','sending','uncertain','confirmed');
CREATE UNIQUE INDEX receipt_note ON delivery(source, remote_note_id) WHERE state = 'confirmed';
CREATE INDEX delivery_group_state ON delivery(group_id, state);
