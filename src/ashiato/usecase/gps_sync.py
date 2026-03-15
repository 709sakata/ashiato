"""
あしあとプロジェクト - GPS と文字起こしの時刻同期

GpsPoint（UTC タイムスタンプ）と transcript_rows（録音開始からの相対秒）を
recording_start_jst を基準に結びつける純粋関数モジュール。
I/O なし・外部依存なし。
"""

import bisect
from datetime import datetime, timezone, timedelta
from typing import Optional

from ashiato.infra.gps_reader import GpsPoint, GPS_MAX_OFFSET_SEC


def sync_gps_to_transcript(
    transcript_rows: list[dict],
    gps_points: list[GpsPoint],
    recording_start_jst: datetime,
) -> list[tuple[dict, Optional[GpsPoint]]]:
    """
    各発言行に最近傍の GpsPoint を対応付けて返す。

    Args:
        transcript_rows:
            mapped CSV の行リスト。各行に 'start'（録音開始からの相対秒）が必要。
        gps_points:
            UTC タイムスタンプ昇順でソート済みの GpsPoint リスト。
        recording_start_jst:
            録音開始時刻（JST-aware datetime）。ユーザーが _meta.txt に入力した値。

    Returns:
        list of (row, nearest_gps_point_or_None)
        GPS_MAX_OFFSET_SEC（5分）を超えて離れている場合は None を返す。
    """
    if not gps_points:
        return [(row, None) for row in transcript_rows]

    recording_start_utc = recording_start_jst.astimezone(timezone.utc)
    # 検索用にタイムスタンプリストを作成
    ts_list = [p.timestamp for p in gps_points]

    result = []
    for row in transcript_rows:
        try:
            start_sec = float(row.get("start", 0))
        except (ValueError, TypeError):
            result.append((row, None))
            continue

        abs_utc = recording_start_utc + timedelta(seconds=start_sec)

        # bisect_left で挿入位置を探す（比較可能にするため .replace(tzinfo=...) 不要、同一 tzinfo）
        idx = bisect.bisect_left(ts_list, abs_utc)

        # 候補を最大2件（前後）から最近傍を選ぶ
        candidates = []
        if idx < len(gps_points):
            candidates.append(gps_points[idx])
        if idx > 0:
            candidates.append(gps_points[idx - 1])

        if not candidates:
            result.append((row, None))
            continue

        nearest = min(candidates, key=lambda p: abs((p.timestamp - abs_utc).total_seconds()))
        offset_sec = abs((nearest.timestamp - abs_utc).total_seconds())

        if offset_sec >= GPS_MAX_OFFSET_SEC:
            result.append((row, None))
        else:
            result.append((row, nearest))

    return result


def parse_recording_start_jst(date_str: str, time_str: str) -> Optional[datetime]:
    """
    セッション日付（'2026年03月15日' 形式または 'YYYY-MM-DD' 形式）と
    時刻文字列（'09:30' 形式）から JST-aware datetime を返す。
    パース失敗時は None を返す。

    Args:
        date_str: meta['date'] の値（例: '2026年03月15日' / '2026-03-15'）
        time_str: meta['recording_start'] の値（例: '09:30'）
    """
    if not time_str:
        return None

    _JST = timezone(timedelta(hours=9))

    # 日付パース
    dt = None
    for fmt in ("%Y年%m月%d日", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            dt = datetime.strptime(date_str.strip(), fmt)
            break
        except ValueError:
            continue
    if dt is None:
        return None

    # 時刻パース
    t = None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            t = datetime.strptime(time_str.strip(), fmt)
            break
        except ValueError:
            continue
    if t is None:
        return None

    return datetime(dt.year, dt.month, dt.day, t.hour, t.minute, t.second, tzinfo=_JST)
