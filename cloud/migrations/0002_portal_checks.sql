-- Existing synced_at values may be report/hand-edit timestamps. Never grandfather them.
ALTER TABLE policies ADD COLUMN portal_run_at TEXT;
ALTER TABLE batches ADD COLUMN portal_skipped TEXT NOT NULL DEFAULT '[]';
CREATE TABLE portal_snapshot (id INTEGER PRIMARY KEY CHECK (id = 1), started_at TEXT NOT NULL);
