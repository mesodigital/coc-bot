-- COC-BOT schema (database cocbot, Postgres 15 di server A5)
-- Satu musim CWL punya 7 round; tiap round 1 war per klan yang dipantau.
-- Run in one transaction. Serialize concurrent CWL initializers in this schema.
SELECT pg_advisory_xact_lock(hashtext('cocbot.cwl.schema'), hashtext(current_schema()));

CREATE TABLE IF NOT EXISTS seasons (
    season       TEXT NOT NULL,
    clan_tag     TEXT NOT NULL,
    league_id    INT,
    league_name  TEXT,
    state        TEXT,
    updated_at   TIMESTAMPTZ DEFAULT now(),
    notify_since TIMESTAMPTZ,
    PRIMARY KEY (season, clan_tag)
);

CREATE TABLE IF NOT EXISTS rounds (
    id               SERIAL PRIMARY KEY,
    season           TEXT NOT NULL,
    round_no         INT NOT NULL,
    war_tag          TEXT NOT NULL,
    clan_tag         TEXT NOT NULL,
    opponent_tag     TEXT,
    opponent_name    TEXT,
    opponent_level   INT,
    team_size        INT,
    state            TEXT,
    prep_start       TIMESTAMPTZ,
    start_time       TIMESTAMPTZ,
    end_time         TIMESTAMPTZ,
    our_stars        INT,
    our_destruction  NUMERIC(5,2),
    our_attacks      INT,
    opp_stars        INT,
    opp_destruction  NUMERIC(5,2),
    opp_attacks      INT,
    created_at       TIMESTAMPTZ DEFAULT now(),
    updated_at       TIMESTAMPTZ DEFAULT now(),
    UNIQUE (season, clan_tag, round_no)
);

-- Roster klan kita per round (daftar peserta CWL, bukan roster klan).
-- Dipakai untuk transfer pemain (banding round sebelumnya) dan daftar belum attack.
CREATE TABLE IF NOT EXISTS round_members (
    id           SERIAL PRIMARY KEY,
    round_id     INT REFERENCES rounds(id) ON DELETE CASCADE,
    player_tag   TEXT NOT NULL,
    player_name  TEXT,
    town_hall    INT,
    UNIQUE (round_id, player_tag)
);

-- Hasil tiap klan di tiap round (8 baris per round: kedua sisi dari 4 war).
-- monitor_clan_tag scopes the standings; clan_tag identifies a participant.
CREATE TABLE IF NOT EXISTS war_results (
    id               SERIAL PRIMARY KEY,
    season           TEXT NOT NULL,
    monitor_clan_tag TEXT NOT NULL,
    round_no         INT NOT NULL,
    war_tag          TEXT NOT NULL,
    clan_tag         TEXT NOT NULL,
    clan_name        TEXT,
    stars            INT,
    destruction      NUMERIC(5,2),
    attacks          INT,
    UNIQUE (season, monitor_clan_tag, round_no, clan_tag)
);

-- Log notifikasi terkirim (sekaligus anti-dobel: UNIQUE round_id+kind).
CREATE TABLE IF NOT EXISTS notifications (
    id         SERIAL PRIMARY KEY,
    round_id   INT REFERENCES rounds(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    sent_at    TIMESTAMPTZ DEFAULT now(),
    target     TEXT,
    body       TEXT,
    UNIQUE (round_id, kind)
);

-- Snapshot final per peserta. Baris dengan attacks = 0 adalah peserta yang absen.
CREATE TABLE IF NOT EXISTS round_player_stats (
    round_id          INT REFERENCES rounds(id) ON DELETE CASCADE,
    player_tag        TEXT NOT NULL,
    player_name       TEXT NOT NULL,
    attacks           INT NOT NULL,
    stars             INT NOT NULL,
    destruction_total NUMERIC(7,2) NOT NULL,
    three_stars       INT NOT NULL,
    zero_stars        INT NOT NULL,
    one_star          INT NOT NULL,
    PRIMARY KEY (round_id, player_tag)
);

-- Rekap dicatat terpisah dari notifikasi per ronde.
CREATE TABLE IF NOT EXISTS season_summary_notifications (
    season   TEXT NOT NULL,
    clan_tag TEXT NOT NULL,
    sent_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    target   TEXT NOT NULL,
    body     TEXT NOT NULL,
    PRIMARY KEY (season, clan_tag)
);

-- Upgrade the shipped v1 keys in place, keeping IDs and round_id references.
-- V1 had one monitored clan per season. The only ownership evidence used is
-- exactly one distinct stored rounds.clan_tag for the season. Backfilled standings
-- can lack a corresponding round row; participant tags do not prove ownership.
-- With no evidence or conflicting tags, keep the rows under the reserved ''
-- scope. Compare tags as stored; do not normalize or merge them.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'rounds'::regclass
          AND conname = 'rounds_season_clan_tag_round_no_key'
    ) THEN
        ALTER TABLE rounds DROP CONSTRAINT rounds_season_round_no_key,
            ADD UNIQUE (season, clan_tag, round_no);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 'seasons'::regclass AND attname = 'clan_tag' AND NOT attisdropped
    ) THEN
        ALTER TABLE seasons ADD COLUMN clan_tag TEXT, ADD COLUMN notify_since TIMESTAMPTZ;
        UPDATE seasons AS s SET clan_tag = COALESCE((
            SELECT MIN(r.clan_tag) FROM rounds AS r WHERE r.season = s.season
            HAVING COUNT(DISTINCT r.clan_tag) = 1
        ), '');
        ALTER TABLE seasons ALTER COLUMN clan_tag SET NOT NULL,
            DROP CONSTRAINT seasons_pkey, ADD PRIMARY KEY (season, clan_tag);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 'war_results'::regclass
          AND attname = 'monitor_clan_tag' AND NOT attisdropped
    ) THEN
        ALTER TABLE war_results ADD COLUMN monitor_clan_tag TEXT;
        UPDATE war_results AS w SET monitor_clan_tag = COALESCE((
            SELECT MIN(r.clan_tag) FROM rounds AS r WHERE r.season = w.season
            HAVING COUNT(DISTINCT r.clan_tag) = 1
        ), '');
        ALTER TABLE war_results ALTER COLUMN monitor_clan_tag SET NOT NULL,
            DROP CONSTRAINT war_results_season_round_no_clan_tag_key,
            ADD UNIQUE (season, monitor_clan_tag, round_no, clan_tag);
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS idx_rounds_season ON rounds(season, round_no);
CREATE INDEX IF NOT EXISTS idx_war_results_season ON war_results(season, round_no);
