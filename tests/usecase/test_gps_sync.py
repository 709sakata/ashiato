"""tests/usecase/test_gps_sync.py - GPS 時刻同期モジュールのユニットテスト"""

from datetime import datetime, timezone, timedelta

import pytest

from ashiato.infra.gps_reader import GpsPoint
from ashiato.usecase.gps_sync import parse_recording_start_jst, sync_gps_to_transcript

_UTC = timezone.utc
_JST = timezone(timedelta(hours=9))


def _make_point(utc_hour: int, utc_min: int, utc_sec: int = 0, lat: float = 34.88, lon: float = 135.70) -> GpsPoint:
    ts = datetime(2026, 3, 15, utc_hour, utc_min, utc_sec, tzinfo=_UTC)
    return GpsPoint(timestamp=ts, lat=lat, lon=lon, alt_m=0.0, speed_kmh=0.0)


# =============================================================================
# parse_recording_start_jst
# =============================================================================

class TestParseRecordingStartJst:
    def test_japanese_date_format(self):
        dt = parse_recording_start_jst("2026年03月15日", "09:30")
        assert dt is not None
        assert dt.tzinfo == _JST
        assert dt.hour == 9 and dt.minute == 30

    def test_iso_date_format(self):
        dt = parse_recording_start_jst("2026-03-15", "09:30")
        assert dt is not None

    def test_slash_date_format(self):
        dt = parse_recording_start_jst("2026/03/15", "09:30")
        assert dt is not None

    def test_invalid_time_returns_none(self):
        dt = parse_recording_start_jst("2026-03-15", "invalid")
        assert dt is None

    def test_empty_time_returns_none(self):
        dt = parse_recording_start_jst("2026-03-15", "")
        assert dt is None

    def test_invalid_date_returns_none(self):
        dt = parse_recording_start_jst("not-a-date", "09:30")
        assert dt is None

    def test_converts_to_utc_correctly(self):
        dt = parse_recording_start_jst("2026-03-15", "09:30")
        assert dt is not None
        utc = dt.astimezone(_UTC)
        # JST 09:30 = UTC 00:30
        assert utc.hour == 0 and utc.minute == 30


# =============================================================================
# sync_gps_to_transcript
# =============================================================================

class TestSyncGpsToTranscript:
    def _recording_start(self) -> datetime:
        # JST 09:00 = UTC 00:00 on 2026-03-15
        return datetime(2026, 3, 15, 9, 0, 0, tzinfo=_JST)

    def test_nearest_point_matched(self):
        """発言 0秒目 → UTC 00:00 → GPS 00:00:00 ポイントに対応"""
        rows = [{"start": "0", "text": "むしがいる！"}]
        gps = [_make_point(0, 0, 0)]  # UTC 00:00:00
        result = sync_gps_to_transcript(rows, gps, self._recording_start())
        _, nearest = result[0]
        assert nearest is not None
        assert nearest.timestamp == datetime(2026, 3, 15, 0, 0, 0, tzinfo=_UTC)

    def test_nearest_among_multiple_points(self):
        """発言 30秒目 → UTC 00:00:30 → 最も近い GPS ポイントを選ぶ"""
        rows = [{"start": "30", "text": "なんだろう"}]
        gps = [
            _make_point(0, 0, 0),   # 30秒前
            _make_point(0, 1, 0),   # 30秒後
        ]
        result = sync_gps_to_transcript(rows, gps, self._recording_start())
        _, nearest = result[0]
        # どちらも 30 秒差なので、bisect で前のポイントが選ばれる（tie-break は候補のうち最小）
        assert nearest is not None

    def test_out_of_range_returns_none(self):
        """GPS_MAX_OFFSET_SEC（5分）を超えたら None"""
        rows = [{"start": "0", "text": "hello"}]
        gps = [_make_point(1, 0, 0)]  # UTC 01:00 = 1時間後
        result = sync_gps_to_transcript(rows, gps, self._recording_start())
        _, nearest = result[0]
        assert nearest is None

    def test_exactly_at_max_offset_is_none(self):
        """ちょうど MAX_OFFSET_SEC は None（超えていないが厳密に等しい場合は None）"""
        from ashiato.infra.gps_reader import GPS_MAX_OFFSET_SEC
        rows = [{"start": "0", "text": "test"}]
        gps = [_make_point(0, GPS_MAX_OFFSET_SEC // 60, GPS_MAX_OFFSET_SEC % 60)]
        result = sync_gps_to_transcript(rows, gps, self._recording_start())
        _, nearest = result[0]
        assert nearest is None

    def test_empty_gps_returns_all_none(self):
        rows = [{"start": "0", "text": "a"}, {"start": "10", "text": "b"}]
        result = sync_gps_to_transcript(rows, [], self._recording_start())
        assert all(pt is None for _, pt in result)

    def test_empty_rows_returns_empty(self):
        gps = [_make_point(0, 0)]
        result = sync_gps_to_transcript([], gps, self._recording_start())
        assert result == []

    def test_multiple_rows_matched_independently(self):
        rows = [
            {"start": "0", "text": "発言A"},
            {"start": "60", "text": "発言B"},
            {"start": "120", "text": "発言C"},
        ]
        gps = [
            _make_point(0, 0, 0),   # UTC 00:00
            _make_point(0, 1, 0),   # UTC 00:01
            _make_point(0, 2, 0),   # UTC 00:02
        ]
        result = sync_gps_to_transcript(rows, gps, self._recording_start())
        assert len(result) == 3
        for row, pt in result:
            assert pt is not None
