-- Existing active schedules acquire a baseline without regenerating their rows.
ALTER TABLE schedule_generations ADD COLUMN lineup_fingerprint TEXT;
