ALTER TABLE term ADD COLUMN merge_history_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(merge_history_json));
CREATE INDEX term_redirect ON term(merged_into);
