-- COC-BOT schema (database cocbot, Postgres 15 di server A5)
-- Satu musim CWL punya 7 round; tiap round 1 war untuk klan kita.

CREATE TABLE IF NOT EXISTS seasons (
    season      TEXT PRIMARY KEY,
    league_id   INT,
    league_name TEXT,
    state       TEXT,
    updated_at  TIMESTAMPTZ DEFAULT now()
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
    UNIQUE (season, round_no)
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
-- Dipakai untuk menghitung klasemen (total bintang, tiebreak rata-rata destruction).
CREATE TABLE IF NOT EXISTS war_results (
    id           SERIAL PRIMARY KEY,
    season       TEXT NOT NULL,
    round_no     INT NOT NULL,
    war_tag      TEXT NOT NULL,
    clan_tag     TEXT NOT NULL,
    clan_name    TEXT,
    stars        INT,
    destruction  NUMERIC(5,2),
    attacks      INT,
    UNIQUE (season, round_no, clan_tag)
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

CREATE INDEX IF NOT EXISTS idx_rounds_season ON rounds(season, round_no);
CREATE INDEX IF NOT EXISTS idx_war_results_season ON war_results(season, round_no);
