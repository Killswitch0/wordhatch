-- A card can hold separate recordings of its meaning and example.
CREATE TABLE draft_asset_new (
    draft_id INTEGER NOT NULL REFERENCES draft(id),
    slot TEXT NOT NULL CHECK (slot IN ('audio','audio_meaning','audio_example','image')),
    digest TEXT NOT NULL REFERENCES asset(digest),
    recipe_key TEXT REFERENCES asset_recipe(recipe_key),
    provenance_json TEXT NOT NULL CHECK (json_valid(provenance_json)),
    stale INTEGER NOT NULL DEFAULT 0 CHECK (stale IN (0,1)),
    PRIMARY KEY (draft_id,slot)
);
INSERT INTO draft_asset_new SELECT draft_id,slot,digest,recipe_key,provenance_json,stale FROM draft_asset;
DROP TABLE draft_asset;
ALTER TABLE draft_asset_new RENAME TO draft_asset;
CREATE INDEX draft_asset_recipe ON draft_asset(recipe_key);
