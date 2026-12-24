ALTER TABLE batch ADD COLUMN confirmed_at TEXT;
ALTER TABLE batch ADD COLUMN parent_batch_id INTEGER REFERENCES batch(id);
UPDATE batch SET confirmed_at = received_at;
