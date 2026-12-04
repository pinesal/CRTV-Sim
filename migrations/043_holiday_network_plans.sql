CREATE TABLE holiday_network_plans (
    plan_key TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    input_fingerprint TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Seasonal projections survive legacy locked snapshots and normal schedule
-- housekeeping without changing their regular/weekly progress or timeline.
CREATE TABLE holiday_network_progress (
    channel_slug TEXT NOT NULL REFERENCES channels(slug) ON DELETE CASCADE,
    holiday_slug TEXT NOT NULL,
    reset_token TEXT NOT NULL,
    schedule_date TEXT NOT NULL,
    state_json TEXT NOT NULL,
    PRIMARY KEY (channel_slug, holiday_slug, reset_token, schedule_date)
);
