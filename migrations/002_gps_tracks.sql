-- =============================================================================
-- あしあとプロジェクト - GPS トラック管理スキーマ
-- 適用方法: Supabase Dashboard → SQL Editor に貼り付けて実行
-- 前提: migrations/001_initial_schema.sql 適用済み
-- =============================================================================

-- GPS 軌跡ヘッダー（セッションに紐付く）
CREATE TABLE IF NOT EXISTS gps_tracks (
  id           UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id   UUID        NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  device_model TEXT        NOT NULL DEFAULT 'SMGPSFCA',
  raw_format   TEXT        NOT NULL CHECK(raw_format IN ('nmea', 'csv')),
  created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gps_tracks_session ON gps_tracks(session_id);

-- GPS 計測ポイント（1秒〜数秒間隔で記録）
CREATE TABLE IF NOT EXISTS gps_points (
  id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
  track_id    UUID        NOT NULL REFERENCES gps_tracks(id) ON DELETE CASCADE,
  recorded_at TIMESTAMPTZ NOT NULL,
  latitude    FLOAT8      NOT NULL,
  longitude   FLOAT8      NOT NULL,
  altitude_m  FLOAT4,
  speed_kmh   FLOAT4,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gps_points_track       ON gps_points(track_id);
CREATE INDEX IF NOT EXISTS idx_gps_points_recorded_at ON gps_points(recorded_at);
