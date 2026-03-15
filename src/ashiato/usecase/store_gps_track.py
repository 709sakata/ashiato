#!/usr/bin/env python3
"""
あしあとプロジェクト - GPS トラックを Supabase DB に蓄積

使い方:
  PYTHONPATH=src python3 src/ashiato/usecase/store_gps_track.py \
      --session-date 2026-03-15 walk.log

前提:
  - 環境変数 SUPABASE_DB_URL が設定されていること
  - migrations/002_gps_tracks.sql を Supabase SQL Editor で適用済みであること
"""

import argparse
import sys

from ashiato.infra.db import Connection, get_connection
from ashiato.infra.gps_reader import GpsPoint, compute_summary, load_gps_file


# =============================================================================
# セッション検索
# =============================================================================

def find_session_by_date(conn: Connection, date_str: str) -> str:
    """
    日付文字列（YYYY-MM-DD）でセッションを検索して session UUID を返す。
    0件: RuntimeError
    複数件: 一覧を表示して番号入力で選択（中断しない）
    """
    rows = conn.execute(
        "SELECT id, date, activity_detail FROM sessions WHERE date = %s ORDER BY created_at",
        (date_str,),
    ).fetchall()

    if not rows:
        raise RuntimeError(
            f"日付 {date_str} のセッションが DB に存在しません。"
            f"先に 'bash ashiato.sh store evidence_XXX.json' を実行してください。"
        )

    if len(rows) == 1:
        return str(rows[0]["id"])

    print(f"\n⚠️  {date_str} に {len(rows)} 件のセッションが見つかりました:")
    for i, r in enumerate(rows, 1):
        detail = r["activity_detail"] or "（活動名なし）"
        print(f"  [{i}] {r['date']} | {detail[:40]} | id={r['id']}")

    while True:
        ans = input(f"使用するセッション番号を入力してください [1-{len(rows)}]: ").strip()
        try:
            idx = int(ans) - 1
            if 0 <= idx < len(rows):
                return str(rows[idx]["id"])
        except ValueError:
            pass
        print(f"  1 〜 {len(rows)} の番号を入力してください")


# =============================================================================
# GPS トラック保存
# =============================================================================

def store_track(
    session_id: str,
    points: list[GpsPoint],
    raw_format: str,
    conn: Connection,
) -> str:
    """gps_tracks と gps_points を挿入して track_id を返す。"""
    row = conn.execute(
        "INSERT INTO gps_tracks (session_id, device_model, raw_format) "
        "VALUES (%s, %s, %s) RETURNING id",
        (session_id, "SMGPSFCA", raw_format),
    ).fetchone()
    track_id = str(row["id"])

    conn.executemany(
        "INSERT INTO gps_points (track_id, recorded_at, latitude, longitude, altitude_m, speed_kmh) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        [
            (track_id, p.timestamp, p.lat, p.lon, p.alt_m, p.speed_kmh)
            for p in points
        ],
    )
    return track_id


# =============================================================================
# エントリポイント
# =============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="GPS ログファイルを Supabase DB に蓄積",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
実行例:
  PYTHONPATH=src python3 src/ashiato/usecase/store_gps_track.py \\
      --session-date 2026-03-15 walk.log
  PYTHONPATH=src python3 src/ashiato/usecase/store_gps_track.py \\
      --session-date 2026-03-15 --session-id <UUID> walk.log
""",
    )
    parser.add_argument("logfile", help="GPS ログファイルのパス（.log / .nmea / .csv）")
    parser.add_argument("--session-date", required=True, metavar="YYYY-MM-DD", help="セッション日付")
    parser.add_argument(
        "--session-id", default=None, metavar="UUID",
        help="session UUID を直接指定（同日に複数セッションがある場合）",
    )
    args = parser.parse_args()

    print(f"📡 GPS ファイルを読み込み中: {args.logfile}")
    try:
        points, fmt = load_gps_file(args.logfile)
    except (ValueError, OSError) as e:
        print(f"❌ エラー: {e}", file=sys.stderr)
        sys.exit(1)

    summary = compute_summary(points)
    print(f"  形式: {fmt.upper()}")
    print(f"  ポイント数: {len(points)}")
    print(f"  総移動距離: {summary['total_distance_m']:.0f} m")
    print(f"  活動時間: {summary['duration_min']:.1f} 分")
    print(f"  最高高度: {summary['max_altitude_m']:.1f} m")

    conn = get_connection()
    try:
        if args.session_id:
            session_id = args.session_id
        else:
            session_id = find_session_by_date(conn, args.session_date)

        track_id = store_track(session_id, points, fmt, conn)
        conn.commit()
    except RuntimeError as e:
        print(f"\n❌ {e}", file=sys.stderr)
        conn.close()
        sys.exit(1)
    except Exception:
        conn.rollback()
        conn.close()
        raise
    else:
        conn.close()

    print(f"\n✅ GPS 軌跡を保存しました（{len(points)} ポイント）")
    print(f"   セッション: {args.session_date}")
    print(f"   トラック ID: {track_id}")


if __name__ == "__main__":
    main()
