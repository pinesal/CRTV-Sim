-- Compact published advertising history survives detailed schedule pruning.
CREATE TABLE advertising_usage_days (
    channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
    schedule_date TEXT NOT NULL,
    generation_id INTEGER NOT NULL,
    PRIMARY KEY (channel_id, schedule_date)
);
CREATE TABLE advertising_daily_usage (
    channel_id INTEGER NOT NULL,
    schedule_date TEXT NOT NULL,
    daypart_slug TEXT NOT NULL,
    asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    airing_count INTEGER NOT NULL CHECK (airing_count > 0),
    last_ends_at TEXT NOT NULL,
    PRIMARY KEY (channel_id, schedule_date, daypart_slug, asset_id),
    FOREIGN KEY (channel_id, schedule_date)
        REFERENCES advertising_usage_days(channel_id, schedule_date) ON DELETE CASCADE
);
ALTER TABLE schedule_generations ADD COLUMN advertising_input_fingerprint TEXT;
