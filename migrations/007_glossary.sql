ALTER TABLE draft ADD COLUMN field_meta_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(field_meta_json));

CREATE TABLE glossary_import (
    id INTEGER PRIMARY KEY,
    source_name TEXT NOT NULL,
    language TEXT NOT NULL,
    raw BLOB NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE glossary_entry (
    id INTEGER PRIMARY KEY,
    import_id INTEGER NOT NULL REFERENCES glossary_import(id),
    language TEXT NOT NULL,
    key TEXT NOT NULL,
    display TEXT NOT NULL,
    answer TEXT NOT NULL,
    example TEXT NOT NULL DEFAULT '',
    UNIQUE (import_id, language, key, answer, example)
);
CREATE INDEX glossary_lookup ON glossary_entry(language,key);
