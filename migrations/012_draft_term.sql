-- Every card looks up the earlier exports of its word. Without this, each lookup reads all past exports.
CREATE INDEX draft_term ON draft(term_id, state);
