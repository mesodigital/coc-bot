CREATE TABLE IF NOT EXISTS raid_rosters (
    clan_tag     TEXT NOT NULL,
    start_time   TIMESTAMPTZ NOT NULL,
    observed_at  TIMESTAMPTZ NOT NULL,
    roster       JSONB NOT NULL,
    PRIMARY KEY (clan_tag, start_time)
);
