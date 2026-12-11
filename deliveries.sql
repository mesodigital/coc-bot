CREATE TABLE IF NOT EXISTS notification_events (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    mode        TEXT NOT NULL,
    clan_tag    TEXT NOT NULL,
    identity    TEXT NOT NULL,
    kind        TEXT NOT NULL,
    body        TEXT NOT NULL,
    expires_at  TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (mode, clan_tag, identity, kind)
);

CREATE TABLE IF NOT EXISTS notification_deliveries (
    event_id        BIGINT NOT NULL REFERENCES notification_events(id) ON DELETE CASCADE,
    target          TEXT NOT NULL,
    sent_at         TIMESTAMPTZ,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (event_id, target)
);

CREATE INDEX IF NOT EXISTS notification_deliveries_pending_idx
    ON notification_deliveries (next_attempt_at) WHERE sent_at IS NULL;
