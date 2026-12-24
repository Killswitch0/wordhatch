CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL CHECK (json_valid(value_json)),
    revision INTEGER NOT NULL CHECK (revision > 0)
);

CREATE TABLE scan (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    state TEXT NOT NULL CHECK (state IN ('running', 'complete', 'failed', 'superseded')),
    config_revision INTEGER NOT NULL,
    coverage_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(coverage_json)),
    counts_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(counts_json))
);
CREATE INDEX scan_source_state ON scan(source, state, id);

CREATE TABLE observation (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    note_id TEXT NOT NULL,
    slot TEXT NOT NULL,
    term_id INTEGER NOT NULL REFERENCES term(id),
    raw_form TEXT NOT NULL,
    type_id TEXT NOT NULL,
    decks_json TEXT NOT NULL CHECK (json_valid(decks_json)),
    first_scan INTEGER NOT NULL REFERENCES scan(id),
    last_scan INTEGER NOT NULL REFERENCES scan(id),
    ended_scan INTEGER REFERENCES scan(id),
    end_reason TEXT,
    CHECK ((ended_scan IS NULL AND end_reason IS NULL) OR
           (ended_scan IS NOT NULL AND end_reason IS NOT NULL))
);
CREATE UNIQUE INDEX current_slot ON observation(source, note_id, slot)
WHERE ended_scan IS NULL;
CREATE INDEX observation_term_source ON observation(term_id, source, ended_scan);
