CREATE TABLE IF NOT EXISTS classic_war_notifications (
    clan_tag     TEXT NOT NULL,
    opponent_tag TEXT NOT NULL,
    start_time   TIMESTAMPTZ NOT NULL,
    kind         TEXT NOT NULL,
    sent_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    target       TEXT NOT NULL,
    body         TEXT NOT NULL,
    PRIMARY KEY (clan_tag, opponent_tag, start_time, kind)
);

CREATE TABLE IF NOT EXISTS classic_wars (
    clan_tag           TEXT NOT NULL,
    opponent_tag       TEXT NOT NULL,
    start_time         TIMESTAMPTZ NOT NULL,
    preparation_start  TIMESTAMPTZ,
    end_time           TIMESTAMPTZ NOT NULL,
    state              TEXT NOT NULL,
    team_size          INT NOT NULL,
    attacks_per_member INT NOT NULL,
    first_observed_at  TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
    last_observed_at   TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (clan_tag, opponent_tag, start_time)
);

CREATE TABLE IF NOT EXISTS classic_war_snapshots (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    clan_tag           TEXT NOT NULL,
    opponent_tag       TEXT NOT NULL,
    start_time         TIMESTAMPTZ NOT NULL,
    end_time           TIMESTAMPTZ NOT NULL,
    team_size          INT NOT NULL,
    attacks_per_member INT NOT NULL,
    first_observed_at  TIMESTAMPTZ NOT NULL,
    last_observed_at   TIMESTAMPTZ NOT NULL,
    payload            JSONB NOT NULL,
    FOREIGN KEY (clan_tag, opponent_tag, start_time)
        REFERENCES classic_wars (clan_tag, opponent_tag, start_time) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_classic_war_snapshots_key
    ON classic_war_snapshots (clan_tag, opponent_tag, start_time);

CREATE INDEX IF NOT EXISTS idx_classic_war_snapshots_ended
    ON classic_war_snapshots (clan_tag, opponent_tag, start_time, last_observed_at DESC, id DESC)
    WHERE payload->>'state' = 'warEnded';

CREATE TABLE IF NOT EXISTS classic_war_clan_profiles (
    clan_tag     TEXT NOT NULL,
    opponent_tag TEXT NOT NULL,
    start_time   TIMESTAMPTZ NOT NULL,
    profile_tag  TEXT NOT NULL,
    payload      JSONB NOT NULL,
    observed_at  TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (clan_tag, opponent_tag, start_time, profile_tag),
    FOREIGN KEY (clan_tag, opponent_tag, start_time)
        REFERENCES classic_wars (clan_tag, opponent_tag, start_time) ON DELETE CASCADE
);

CREATE OR REPLACE VIEW classic_war_player_results AS
WITH ended AS (
    SELECT DISTINCT ON (clan_tag, opponent_tag, start_time)
           clan_tag, opponent_tag, start_time, end_time, team_size, attacks_per_member, payload
    FROM classic_war_snapshots
    WHERE payload->>'state' = 'warEnded'
    ORDER BY clan_tag, opponent_tag, start_time, last_observed_at DESC, id DESC
), monitored AS (
    SELECT ended.*,
           CASE
               WHEN payload->'clan'->>'tag' = clan_tag THEN payload->'clan'
               WHEN payload->'opponent'->>'tag' = clan_tag THEN payload->'opponent'
           END AS side
    FROM ended
)
SELECT w.clan_tag, w.opponent_tag, w.start_time, w.end_time, w.team_size,
       member.data->>'tag' AS player_tag,
       member.data->>'name' AS player_name,
       (member.data->>'townhallLevel')::INT AS town_hall,
       (member.data->>'mapPosition')::INT AS map_position,
       stats.stars, stats.attacks_used, w.attacks_per_member,
       GREATEST(w.attacks_per_member - stats.attacks_used, 0) AS remaining
FROM monitored AS w
CROSS JOIN LATERAL jsonb_array_elements(NULLIF(w.side->'members', 'null'::jsonb)) AS member(data)
CROSS JOIN LATERAL (
    SELECT COALESCE(SUM((attack.data->>'stars')::INT), 0)::INT AS stars,
           COUNT(*)::INT AS attacks_used
    FROM jsonb_array_elements(NULLIF(member.data->'attacks', 'null'::jsonb)) AS attack(data)
) AS stats;
