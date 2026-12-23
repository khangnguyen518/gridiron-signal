"""One-time historical backfill of weekly projections into
ff_raw.raw_weekly_projections, same long format as backfill_stats.py.
Real point values only exist from 2018 onward (2016/2017 rows are
placeholder adp-only entries -- see BACKFILL_PROJECTIONS_START_SEASON).
2026 is included so week-1 preseason projections back the draft board.

    python ingestion/backfill_projections.py
"""

import os
import time

import polars as pl
from dotenv import load_dotenv

from bq_helpers import delete_season_rows, load_dataframe
from sleeper_client import get_weekly_projections

load_dotenv()

FANTASY_RELEVANT_POSITIONS = {"QB", "RB", "WR", "TE", "K", "DEF"}
WEEKS = range(1, 19)


def flatten_week(season: int, week: int) -> list[dict]:
    rows = []
    for entry in get_weekly_projections(season, week):
        player = entry.get("player") or {}
        if player.get("position") not in FANTASY_RELEVANT_POSITIONS:
            continue
        player_id = entry.get("player_id") or player.get("player_id")
        if not player_id:
            continue
        for stat_name, stat_value in (entry.get("stats") or {}).items():
            if not isinstance(stat_value, (int, float)):
                continue
            rows.append({
                "player_id": str(player_id),
                "season": season,
                "week": week,
                "stat_name": stat_name,
                "stat_value": float(stat_value),
            })
    return rows


def main():
    start = int(os.environ["BACKFILL_PROJECTIONS_START_SEASON"])
    end = int(os.environ["BACKFILL_PROJECTIONS_END_SEASON"])

    for season in range(start, end + 1):
        season_rows = []
        for week in WEEKS:
            season_rows.extend(flatten_week(season, week))
            time.sleep(0.3)
        delete_season_rows("raw_weekly_projections", season)
        row_count = load_dataframe(pl.DataFrame(season_rows), "raw_weekly_projections", append=True)
        print(f"season {season}: loaded {row_count} projection rows")


if __name__ == "__main__":
    main()
