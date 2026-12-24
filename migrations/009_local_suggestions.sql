CREATE TABLE field_suggestion (
    id INTEGER PRIMARY KEY,
    draft_id INTEGER NOT NULL REFERENCES draft(id),
    revision INTEGER NOT NULL,
    field TEXT NOT NULL CHECK (field IN ('answer','example')),
    value TEXT NOT NULL,
    provenance_json TEXT NOT NULL CHECK (json_valid(provenance_json)),
    state TEXT NOT NULL CHECK (state IN ('pending','accepted','rejected')),
    created_at TEXT NOT NULL
);
CREATE INDEX suggestion_draft ON field_suggestion(draft_id,state,id);
