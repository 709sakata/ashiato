"""
あしあとプロジェクト - GPS ロガーファイルパーサー

対応デバイス: サンコー SMGPSFCA「お散歩ロガー」（NMEA / CSV 自動判別）
依存: stdlib のみ（追加ライブラリ不要）
"""

import math
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

from ashiato.infra.csv_reader import load_csv


# JST = UTC+9
_JST = timezone(timedelta(hours=9))

# 5 分以上離れたポイントは「範囲外」とみなす閾値（秒）
GPS_MAX_OFFSET_SEC = 300


# =============================================================================
# データクラス
# =============================================================================

@dataclass
class GpsPoint:
    timestamp: datetime   # UTC-aware
    lat: float
    lon: float
    alt_m: float          # 0.0 = 不明
    speed_kmh: float      # 0.0 = 不明


# =============================================================================
# フォーマット判定
# =============================================================================

def detect_format(path: str) -> str:
    """先頭の非空白行を見てフォーマットを判定する。'nmea' or 'csv' を返す。"""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line:
                return "nmea" if line.startswith("$") else "csv"
    return "csv"


# =============================================================================
# NMEA パーサー
# =============================================================================

def _verify_checksum(sentence: str) -> bool:
    """$ と * の間のバイト XOR が * 以降の 16 進数と一致するか確認する。"""
    if "*" not in sentence:
        return False
    body, checksum_hex = sentence[1:].rsplit("*", 1)
    checksum_hex = checksum_hex.strip()[:2]
    if len(checksum_hex) < 2:
        return False
    try:
        expected = int(checksum_hex, 16)
    except ValueError:
        return False
    actual = 0
    for ch in body:
        actual ^= ord(ch)
    return actual == expected


def _nmea_coord(value: str, direction: str) -> float:
    """NMEA DDDMM.MMMM → 十進度に変換。direction が S/W なら負値。"""
    if not value:
        return 0.0
    v = float(value)
    degrees = int(v / 100)
    minutes = v - degrees * 100
    decimal = degrees + minutes / 60.0
    return -decimal if direction in ("S", "W") else decimal


def _parse_nmea_time_date(time_field: str, date_field: str) -> datetime | None:
    """
    NMEA 時刻フィールド（hhmmss.ss）と日付フィールド（DDMMYY）を UTC datetime に変換する。
    """
    try:
        hh = int(time_field[0:2])
        mi = int(time_field[2:4])
        ss = int(time_field[4:6])
        dd = int(date_field[0:2])
        mm = int(date_field[2:4])
        yy = int(date_field[4:6])
        year = 2000 + yy if yy < 80 else 1900 + yy
        return datetime(year, mm, dd, hh, mi, ss, tzinfo=timezone.utc)
    except (ValueError, IndexError):
        return None


def parse_nmea(path: str) -> list[GpsPoint]:
    """
    NMEA ファイルをパースして GpsPoint リストを返す（UTC 昇順）。

    - $GPRMC / $GNRMC: 時刻・緯度・経度・速度
    - $GPGGA / $GNGGA: 高度（上記と時刻キーで結合）
    """
    rmc: dict[str, dict] = {}   # key = "HHMMSS" → {ts, lat, lon, speed_kmh}
    gga: dict[str, float] = {}  # key = "HHMMSS" → altitude_m

    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("$"):
                continue
            if not _verify_checksum(line):
                continue
            # チェックサム部を除去してフィールド分割
            body = line.split("*")[0]
            fields = body.split(",")
            sentence_type = fields[0][1:]  # $GPRMC → GPRMC

            if sentence_type in ("GPRMC", "GNRMC"):
                if len(fields) < 10:
                    continue
                if fields[2] != "A":   # A=valid, V=invalid
                    continue
                ts = _parse_nmea_time_date(fields[1], fields[9])
                if ts is None:
                    continue
                lat = _nmea_coord(fields[3], fields[4])
                lon = _nmea_coord(fields[5], fields[6])
                try:
                    speed_knots = float(fields[7]) if fields[7] else 0.0
                except ValueError:
                    speed_knots = 0.0
                speed_kmh = speed_knots * 1.852
                key = fields[1][:6]  # HHMMSS
                rmc[key] = {"ts": ts, "lat": lat, "lon": lon, "speed_kmh": speed_kmh}

            elif sentence_type in ("GPGGA", "GNGGA"):
                if len(fields) < 10:
                    continue
                if fields[6] == "0":   # fix quality 0 = invalid
                    continue
                try:
                    alt_m = float(fields[9]) if fields[9] else 0.0
                except ValueError:
                    alt_m = 0.0
                key = fields[1][:6]
                gga[key] = alt_m

    points = []
    for key, r in rmc.items():
        alt_m = gga.get(key, 0.0)
        points.append(GpsPoint(
            timestamp=r["ts"],
            lat=r["lat"],
            lon=r["lon"],
            alt_m=alt_m,
            speed_kmh=r["speed_kmh"],
        ))

    points.sort(key=lambda p: p.timestamp)
    return points


# =============================================================================
# CSV パーサー
# =============================================================================

_TIMESTAMP_COLS = ("timestamp", "datetime", "time", "日時")
_DATE_COLS      = ("date", "日付")
_TIME_COLS      = ("time", "時刻")
_LAT_COLS       = ("lat", "latitude", "緯度")
_LON_COLS       = ("lon", "longitude", "lng", "経度")
_ALT_COLS       = ("alt", "altitude", "altitude_m", "高度")
_SPEED_COLS     = ("speed", "speed_kmh", "速度")


def _find_col(headers: list[str], candidates: tuple[str, ...]) -> str | None:
    low = [h.lower() for h in headers]
    for c in candidates:
        if c.lower() in low:
            return headers[low.index(c.lower())]
    return None


def _parse_csv_datetime(row: dict, ts_col: str | None, date_col: str | None, time_col: str | None) -> datetime | None:
    """CSV 行から datetime を解釈する。タイムゾーンなしは JST と仮定。"""
    raw = None
    if ts_col and row.get(ts_col):
        raw = row[ts_col].strip()
    elif date_col and time_col and row.get(date_col) and row.get(time_col):
        raw = f"{row[date_col].strip()} {row[time_col].strip()}"
    if not raw:
        return None

    # よく使われるフォーマットを順に試す
    fmts = [
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S.%f",
    ]
    for fmt in fmts:
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_JST)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def parse_csv(path: str) -> list[GpsPoint]:
    """
    GPS CSV ファイルをパースして GpsPoint リストを返す（UTC 昇順）。
    タイムゾーン未指定の場合は JST と仮定して UTC に変換する。
    """
    rows = load_csv(path)
    if not rows:
        return []

    headers = list(rows[0].keys())
    ts_col    = _find_col(headers, _TIMESTAMP_COLS)
    date_col  = _find_col(headers, _DATE_COLS)
    time_col  = _find_col(headers, _TIME_COLS)
    lat_col   = _find_col(headers, _LAT_COLS)
    lon_col   = _find_col(headers, _LON_COLS)
    alt_col   = _find_col(headers, _ALT_COLS)
    speed_col = _find_col(headers, _SPEED_COLS)

    # ts_col と date_col は "time" を共有してしまうので優先度整理
    # "time" が単独で timestamp 候補にもなるが date_col+time_col の組み合わせを優先
    if date_col and time_col and ts_col and ts_col.lower() == "time":
        ts_col = None  # time 列は date+time 組み合わせに使う

    if lat_col is None or lon_col is None:
        raise ValueError(
            f"GPS CSV の緯度・経度列が見つかりません。"
            f"対応列名: 緯度={_LAT_COLS}, 経度={_LON_COLS}。"
            f"実際の列: {headers}"
        )
    if ts_col is None and not (date_col and time_col):
        raise ValueError(
            f"GPS CSV のタイムスタンプ列が見つかりません。"
            f"対応列名: {_TIMESTAMP_COLS} または {_DATE_COLS}+{_TIME_COLS}。"
            f"実際の列: {headers}"
        )

    points = []
    for row in rows:
        dt = _parse_csv_datetime(row, ts_col, date_col, time_col)
        if dt is None:
            continue
        try:
            lat = float(row.get(lat_col, 0) or 0)
            lon = float(row.get(lon_col, 0) or 0)
        except ValueError:
            continue
        if lat == 0.0 and lon == 0.0:
            continue
        try:
            alt_m = float(row.get(alt_col, 0) or 0) if alt_col else 0.0
        except ValueError:
            alt_m = 0.0
        try:
            speed_kmh = float(row.get(speed_col, 0) or 0) if speed_col else 0.0
        except ValueError:
            speed_kmh = 0.0
        points.append(GpsPoint(timestamp=dt, lat=lat, lon=lon, alt_m=alt_m, speed_kmh=speed_kmh))

    points.sort(key=lambda p: p.timestamp)
    return points


# =============================================================================
# 公開 API
# =============================================================================

def load_gps_file(path: str) -> tuple[list[GpsPoint], str]:
    """
    GPS ログファイルを自動判別してパースする。
    Returns:
        (points, format_name)  format_name は 'nmea' or 'csv'
    Raises:
        ValueError: ポイントが1件も取得できなかった場合
    """
    fmt = detect_format(path)
    points = parse_nmea(path) if fmt == "nmea" else parse_csv(path)
    if not points:
        raise ValueError(f"GPS ファイルから有効なポイントを取得できませんでした: {path}")
    return points, fmt


# =============================================================================
# ユーティリティ
# =============================================================================

_EARTH_RADIUS_M = 6_371_000.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """WGS-84 の2点間の大円距離をメートルで返す（Haversine 公式）。"""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return _EARTH_RADIUS_M * 2 * math.asin(math.sqrt(a))


def compute_summary(points: list[GpsPoint]) -> dict:
    """
    GpsPoint リストから行動軌跡サマリーを計算して返す。
    Returns:
        {"total_distance_m": float, "duration_min": float, "max_altitude_m": float}
    """
    if len(points) < 2:
        return {"total_distance_m": 0.0, "duration_min": 0.0, "max_altitude_m": 0.0}

    total_m = 0.0
    for a, b in zip(points, points[1:]):
        total_m += haversine_m(a.lat, a.lon, b.lat, b.lon)

    duration_min = (points[-1].timestamp - points[0].timestamp).total_seconds() / 60.0
    max_alt = max((p.alt_m for p in points if p.alt_m > 0), default=0.0)

    return {
        "total_distance_m": round(total_m, 1),
        "duration_min": round(duration_min, 1),
        "max_altitude_m": round(max_alt, 1),
    }
