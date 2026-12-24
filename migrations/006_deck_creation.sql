CREATE TABLE deck_creation (
    id INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    name TEXT NOT NULL CHECK (length(name)>0),
    snapshot_json TEXT NOT NULL CHECK (json_valid(snapshot_json)),
    state TEXT NOT NULL CHECK (state IN ('ready','sending','uncertain','confirmed','cancelled')),
    deck_id TEXT,
    created_at TEXT NOT NULL,
    attempts_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(attempts_json)),
    CHECK ((state='confirmed' AND deck_id IS NOT NULL) OR (state!='confirmed' AND deck_id IS NULL))
);
CREATE UNIQUE INDEX protected_deck_path ON deck_creation(source,name)
WHERE state IN ('ready','sending','uncertain');
