ALTER TABLE internet_sources ADD COLUMN ordering_mode TEXT NOT NULL DEFAULT 'chronological'
    CHECK (ordering_mode IN ('chronological', 'undated'));
ALTER TABLE internet_sources ADD COLUMN media_type TEXT NOT NULL DEFAULT 'episodes';
ALTER TABLE internet_sources ADD COLUMN current_item_id INTEGER
    REFERENCES remote_episodes(id) ON DELETE SET NULL;
CREATE INDEX idx_internet_jobs_validating_path ON internet_preparation_jobs(final_path)
    WHERE state='validating';
