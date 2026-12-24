CREATE TABLE term (
    id INTEGER PRIMARY KEY,
    language TEXT NOT NULL,
    key TEXT NOT NULL CHECK (length(key) > 0),
    display TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    hints_json TEXT NOT NULL CHECK (json_valid(hints_json)),
    ignored_at TEXT,
    merged_into INTEGER REFERENCES term(id) CHECK (merged_into IS NULL OR merged_into != id),
    created_at TEXT NOT NULL,
    UNIQUE (language, key)
);

ALTER TABLE occurrence ADD COLUMN term_id INTEGER REFERENCES term(id);
CREATE INDEX occurrence_term_date ON occurrence(term_id, encountered_at);

CREATE TABLE draft (
    id INTEGER PRIMARY KEY,
    term_id INTEGER NOT NULL REFERENCES term(id),
    purpose TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL CHECK (state IN ('draft', 'approved', 'rejected', 'exported')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    approved_revision INTEGER,
    fields_json TEXT NOT NULL CHECK (json_valid(fields_json)),
    tags_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(tags_json)),
    target_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(target_json)),
    reason TEXT,
    updated_at TEXT NOT NULL,
    CHECK ((state = 'approved' AND approved_revision IS NOT NULL
            AND approved_revision = revision) OR
           (state != 'approved' AND approved_revision IS NULL))
);

CREATE UNIQUE INDEX pending_purpose ON draft(term_id, purpose)
WHERE state IN ('draft', 'approved');
CREATE INDEX draft_state_date ON draft(state, updated_at);
