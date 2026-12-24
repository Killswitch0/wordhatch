CREATE TABLE asset (
    digest TEXT PRIMARY KEY CHECK (length(digest)=64),
    kind TEXT NOT NULL CHECK (kind IN ('audio','image')),
    format TEXT NOT NULL CHECK (format IN ('wav','mp3','png','jpeg')),
    byte_count INTEGER NOT NULL CHECK (byte_count>0),
    metadata_json TEXT NOT NULL CHECK (json_valid(metadata_json)),
    created_at TEXT NOT NULL
);

CREATE TABLE asset_recipe (
    recipe_key TEXT PRIMARY KEY CHECK (length(recipe_key)=64),
    digest TEXT NOT NULL REFERENCES asset(digest),
    recipe_json TEXT NOT NULL CHECK (json_valid(recipe_json))
);

CREATE TABLE draft_asset (
    draft_id INTEGER NOT NULL REFERENCES draft(id),
    slot TEXT NOT NULL CHECK (slot IN ('audio','image')),
    digest TEXT NOT NULL REFERENCES asset(digest),
    recipe_key TEXT REFERENCES asset_recipe(recipe_key),
    provenance_json TEXT NOT NULL CHECK (json_valid(provenance_json)),
    stale INTEGER NOT NULL DEFAULT 0 CHECK (stale IN (0,1)),
    PRIMARY KEY (draft_id,slot)
);
CREATE INDEX draft_asset_recipe ON draft_asset(recipe_key);

ALTER TABLE delivery ADD COLUMN media_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(media_json));
