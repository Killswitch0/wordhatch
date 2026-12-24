CREATE TABLE IF NOT EXISTS capture_probe (
    id TEXT PRIMARY KEY,
    raw_text TEXT NOT NULL
);

CREATE TABLE batch (
    id INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    source_kind TEXT NOT NULL CHECK (source_kind IN ('text', 'file')),
    received_at TEXT NOT NULL,
    raw BLOB NOT NULL,
    options_json TEXT NOT NULL CHECK (json_valid(options_json)),
    state TEXT NOT NULL CHECK (state IN ('saved', 'processing', 'partial', 'complete')),
    issues_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(issues_json))
);

CREATE TABLE occurrence (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES batch(id),
    locator TEXT NOT NULL,
    raw_form TEXT NOT NULL,
    context_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(context_json)),
    encountered_at TEXT NOT NULL,
    decision_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(decision_json)),
    state TEXT NOT NULL CHECK (state IN ('pending', 'decided', 'review', 'superseded')),
    UNIQUE (batch_id, locator)
);

INSERT INTO batch(request_id, source_kind, received_at, raw, options_json, state)
SELECT id, 'text', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
       CAST(raw_text AS BLOB), '{"language":"en","mode":"lines"}', 'saved'
FROM capture_probe ORDER BY rowid;

DROP TABLE capture_probe;
