"""One-time historical backfill of actual weekly stats into
ff_raw.raw_weekly_stats, in long format: one row per
(player_id, season, week, stat_name). Long format means the scoring join in
dbt doesn't need to know every possible stat key up front -- see
models/intermediate/int_weekly_actual_points.sql.

Also captures each player-week's team/opponent into ff_raw.raw_weekly_matchups
(grain: player_id, season, week) -- this is what strength-of-schedule /
defense-vs-position (fct_defense_vs_position.sql) is built from.

Season/week range comes from .env (BACKFILL_STATS_START_SEASON/END_SEASON).
Regular season weeks 1-18 are requested for every season; Sleeper simply
returns fewer/no rows for weeks that didn't exist yet (e.g. week 18 pre-2021).

    python ingestion/backfill_stats.py
"""

import os
import time

import polars as pl
from dotenv import load_dotenv

from bq_helpers import delete_season_rows, load_dataframe
from sleeper_client import get_weekly_stats

load_dotenv()

FANTASY_RELEVANT_POSITIONS = {"QB", "RB", "WR", "TE", "K", "DEF"}
WEEKS = range(1, 19)


def flatten_week(season: int, week: int) -> tuple[list[dict], list[dict]]:
    stat_rows, matchup_rows = [], []
    for entry in get_weekly_stats(season, week):
        player = entry.get("player") or {}
        if player.get("position") not in FANTASY_RELEVANT_POSITIONS:
            continue
        player_id = entry.get("player_id") or player.get("player_id")
        if not player_id:
            continue
        player_id = str(player_id)
        for stat_name, stat_value in (entry.get("stats") or {}).items():
            if not isinstance(stat_value, (int, float)):
                continue
            stat_rows.append({
                "player_id": player_id,
                "season": season,
                "week": week,
                "stat_name": stat_name,
                "stat_value": float(stat_value),
            })
        if entry.get("team") and entry.get("opponent"):
            matchup_rows.append({
                "player_id": player_id,
                "season": season,
                "week": week,
                "team": entry["team"],
                "opponent": entry["opponent"],
            })
    return stat_rows, matchup_rows


def main():
    start = int(os.environ["BACKFILL_STATS_START_SEASON"])
    end = int(os.environ["BACKFILL_STATS_END_SEASON"])

    for season in range(start, end + 1):
        season_stat_rows, season_matchup_rows = [], []
        for week in WEEKS:
            stat_rows, matchup_rows = flatten_week(season, week)
            season_stat_rows.extend(stat_rows)
            season_matchup_rows.extend(matchup_rows)
            time.sleep(0.3)
        delete_season_rows("raw_weekly_stats", season)
        row_count = load_dataframe(pl.DataFrame(season_stat_rows), "raw_weekly_stats", append=True)
        delete_season_rows("raw_weekly_matchups", season)
        matchup_count = load_dataframe(pl.DataFrame(season_matchup_rows), "raw_weekly_matchups", append=True)
        print(f"season {season}: loaded {row_count} stat rows, {matchup_count} matchup rows")


if __name__ == "__main__":
    main()
