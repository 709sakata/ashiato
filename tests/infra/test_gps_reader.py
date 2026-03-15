"""tests/infra/test_gps_reader.py - GPS ファイルパーサーのユニットテスト"""

import os
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

from ashiato.infra.gps_reader import (
    GpsPoint,
    detect_format,
    parse_nmea,
    parse_csv,
    haversine_m,
    compute_summary,
    load_gps_file,
)

FIXTURES = Path(__file__).parent.parent / "fixtures"

_JST = timezone(timedelta(hours=9))


# =============================================================================
# detect_format
# =============================================================================

class TestDetectFormat:
    def test_nmea_detection(self, tmp_path):
        f = tmp_path / "test.log"
        f.write_text("$GPRMC,000100.000,A,3453.0000,N,13542.0000,E,0.00,0.00,150326,,,A*6C\n")
        assert detect_format(str(f)) == "nmea"

    def test_csv_detection(self, tmp_path):
        f = tmp_path / "test.csv"
        f.write_text("timestamp,lat,lon\n2026-03-15T09:00:00,34.88,135.70\n")
        assert detect_format(str(f)) == "csv"

    def test_empty_file_defaults_csv(self, tmp_path):
        f = tmp_path / "empty.txt"
        f.write_text("")
        assert detect_format(str(f)) == "csv"


# =============================================================================
# parse_nmea
# =============================================================================

class TestParseNmea:
    def test_parses_valid_points_from_fixture(self):
        points = parse_nmea(str(FIXTURES / "sample.nmea"))
        # ステータス V の行（000300）は除外 → 3件
        assert len(points) == 3

    def test_timestamps_are_utc(self):
        points = parse_nmea(str(FIXTURES / "sample.nmea"))
        for p in points:
            assert p.timestamp.tzinfo == timezone.utc

    def test_lat_lon_values(self):
        points = parse_nmea(str(FIXTURES / "sample.nmea"))
        p = points[0]
        # 3453.0000,N → 34 + 53.0000/60 = 34.88333...
        assert abs(p.lat - (34 + 53.0 / 60)) < 1e-4
        # 13542.0000,E → 135 + 42.0000/60 = 135.7
        assert abs(p.lon - (135 + 42.0 / 60)) < 1e-4

    def test_altitude_from_gga(self):
        points = parse_nmea(str(FIXTURES / "sample.nmea"))
        assert points[0].alt_m == pytest.approx(50.0)
        assert points[1].alt_m == pytest.approx(52.0)

    def test_speed_conversion_knots_to_kmh(self):
        points = parse_nmea(str(FIXTURES / "sample.nmea"))
        # 000200 行: 1.00 knots → 1.852 km/h
        assert points[1].speed_kmh == pytest.approx(1.852, rel=1e-3)

    def test_invalid_status_skipped(self):
        points = parse_nmea(str(FIXTURES / "sample.nmea"))
        timestamps = [p.timestamp.strftime("%H%M%S") for p in points]
        assert "000300" not in timestamps

    def test_bad_checksum_skipped(self, tmp_path):
        f = tmp_path / "bad.nmea"
        # チェックサムを意図的に壊す
        f.write_text("$GPRMC,000100.000,A,3453.0000,N,13542.0000,E,0.00,0.00,150326,,,A*FF\n")
        points = parse_nmea(str(f))
        assert len(points) == 0

    def test_sorted_ascending(self):
        points = parse_nmea(str(FIXTURES / "sample.nmea"))
        for a, b in zip(points, points[1:]):
            assert a.timestamp <= b.timestamp

    def test_gnrmc_sentence_type(self, tmp_path):
        """$GNRMC も $GPRMC と同様に処理できること"""
        f = tmp_path / "gnrmc.nmea"
        # $GNRMC のチェックサムを計算
        body = "GNRMC,000100.000,A,3453.0000,N,13542.0000,E,0.00,0.00,150326,,,A"
        cs = 0
        for c in body:
            cs ^= ord(c)
        f.write_text(f"${body}*{cs:02X}\n")
        points = parse_nmea(str(f))
        assert len(points) == 1


# =============================================================================
# parse_csv
# =============================================================================

class TestParseCsv:
    def test_parses_fixture(self):
        points = parse_csv(str(FIXTURES / "sample_gps.csv"))
        assert len(points) == 3

    def test_assumes_jst_when_no_timezone(self):
        points = parse_csv(str(FIXTURES / "sample_gps.csv"))
        # 2026-03-15T09:00:00 JST → 2026-03-15T00:00:00 UTC
        assert points[0].timestamp == datetime(2026, 3, 15, 0, 0, 0, tzinfo=timezone.utc)

    def test_separate_date_time_columns(self, tmp_path):
        f = tmp_path / "split.csv"
        f.write_text("date,time,latitude,longitude\n2026-03-15,09:00:00,34.88,135.70\n")
        points = parse_csv(str(f))
        assert len(points) == 1
        assert abs(points[0].lat - 34.88) < 1e-4

    def test_altitude_and_speed(self):
        points = parse_csv(str(FIXTURES / "sample_gps.csv"))
        assert points[0].alt_m == pytest.approx(50.0)
        assert points[0].speed_kmh == pytest.approx(0.0)

    def test_unknown_lat_column_raises(self, tmp_path):
        f = tmp_path / "bad.csv"
        f.write_text("timestamp,x,y\n2026-03-15T09:00:00,34.88,135.70\n")
        with pytest.raises(ValueError, match="緯度・経度列が見つかりません"):
            parse_csv(str(f))

    def test_unknown_timestamp_column_raises(self, tmp_path):
        f = tmp_path / "bad2.csv"
        f.write_text("ts,lat,lon\n2026-03-15T09:00:00,34.88,135.70\n")
        with pytest.raises(ValueError, match="タイムスタンプ列が見つかりません"):
            parse_csv(str(f))

    def test_utc_aware_timestamp_preserved(self, tmp_path):
        f = tmp_path / "utc.csv"
        f.write_text("timestamp,lat,lon\n2026-03-15T00:00:00+00:00,34.88,135.70\n")
        points = parse_csv(str(f))
        assert points[0].timestamp == datetime(2026, 3, 15, 0, 0, 0, tzinfo=timezone.utc)


# =============================================================================
# haversine_m
# =============================================================================

class TestHaversine:
    def test_tokyo_to_shinjuku(self):
        # 東京駅: 35.6812, 139.7671 / 新宿駅: 35.6896, 139.7005
        d = haversine_m(35.6812, 139.7671, 35.6896, 139.7005)
        assert 5_500 < d < 7_000

    def test_same_point_is_zero(self):
        assert haversine_m(34.88, 135.70, 34.88, 135.70) == pytest.approx(0.0)

    def test_symmetry(self):
        d1 = haversine_m(34.88, 135.70, 34.89, 135.71)
        d2 = haversine_m(34.89, 135.71, 34.88, 135.70)
        assert d1 == pytest.approx(d2)


# =============================================================================
# compute_summary
# =============================================================================

class TestComputeSummary:
    def _make_point(self, ts_utc: datetime, lat: float, lon: float, alt: float = 0.0) -> GpsPoint:
        return GpsPoint(timestamp=ts_utc, lat=lat, lon=lon, alt_m=alt, speed_kmh=0.0)

    def test_two_points(self):
        t1 = datetime(2026, 3, 15, 0, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 3, 15, 0, 30, 0, tzinfo=timezone.utc)  # 30分後
        p1 = self._make_point(t1, 34.88, 135.70)
        p2 = self._make_point(t2, 34.89, 135.71)
        s = compute_summary([p1, p2])
        assert s["duration_min"] == pytest.approx(30.0)
        assert s["total_distance_m"] > 0

    def test_single_point_returns_zeros(self):
        t = datetime(2026, 3, 15, 0, 0, 0, tzinfo=timezone.utc)
        s = compute_summary([self._make_point(t, 34.88, 135.70)])
        assert s == {"total_distance_m": 0.0, "duration_min": 0.0, "max_altitude_m": 0.0}

    def test_max_altitude(self):
        t1 = datetime(2026, 3, 15, 0, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 3, 15, 0, 10, 0, tzinfo=timezone.utc)
        p1 = self._make_point(t1, 34.88, 135.70, alt=50.0)
        p2 = self._make_point(t2, 34.89, 135.71, alt=82.0)
        s = compute_summary([p1, p2])
        assert s["max_altitude_m"] == pytest.approx(82.0)

    def test_empty_points_returns_zeros(self):
        s = compute_summary([])
        assert s == {"total_distance_m": 0.0, "duration_min": 0.0, "max_altitude_m": 0.0}


# =============================================================================
# load_gps_file
# =============================================================================

class TestLoadGpsFile:
    def test_autodetect_nmea(self):
        points, fmt = load_gps_file(str(FIXTURES / "sample.nmea"))
        assert fmt == "nmea"
        assert len(points) == 3

    def test_autodetect_csv(self):
        points, fmt = load_gps_file(str(FIXTURES / "sample_gps.csv"))
        assert fmt == "csv"
        assert len(points) == 3

    def test_empty_nmea_raises(self, tmp_path):
        f = tmp_path / "empty.nmea"
        f.write_text("")
        with pytest.raises(ValueError, match="有効なポイントを取得できませんでした"):
            load_gps_file(str(f))
