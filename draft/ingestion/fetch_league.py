"""One-time/refresh-as-needed: pull league settings (scoring_settings, roster
config), rosters, and users for the league(s) in SLEEPER_LEAGUE_IDS, and load
them into ff_raw.raw_league_scoring_settings / raw_league_meta / raw_rosters.

    python ingestion/fetch_league.py
"""

import os

import polars as pl
from dotenv import load_dotenv

from bq_helpers import load_dataframe
from sleeper_client import get_league, get_rosters, get_users

load_dotenv()


def main():
    league_ids = [x.strip() for x in os.environ["SLEEPER_LEAGUE_IDS"].split(",") if x.strip()]

    scoring_rows, meta_rows, roster_rows = [], [], []
    for league_id in league_ids:
        league = get_league(league_id)
        season = int(league["season"])

        for stat_name, points_per_unit in (league.get("scoring_settings") or {}).items():
            scoring_rows.append({
                "league_id": league_id,
                "season": season,
                "stat_name": stat_name,
                "points_per_unit": float(points_per_unit),
            })

        meta_rows.append({
            "league_id": league_id,
            "season": season,
            "name": league.get("name"),
            "status": league.get("status"),
            "num_teams": league.get("settings", {}).get("num_teams"),
            "roster_positions": ",".join(league.get("roster_positions") or []),
            "previous_league_id": league.get("previous_league_id"),
        })

        users = {u["user_id"]: u.get("display_name") for u in get_users(league_id)}
        for roster in get_rosters(league_id):
            for player_id in (roster.get("players") or []):
                roster_rows.append({
                    "league_id": league_id,
                    "season": season,
                    "roster_id": roster.get("roster_id"),
                    "owner_display_name": users.get(roster.get("owner_id")),
                    "player_id": player_id,
                })

    load_dataframe(pl.DataFrame(scoring_rows), "raw_league_scoring_settings")
    load_dataframe(pl.DataFrame(meta_rows), "raw_league_meta")
    if roster_rows:
        load_dataframe(pl.DataFrame(roster_rows), "raw_rosters")
    print(
        f"Loaded {len(scoring_rows)} scoring rules, {len(meta_rows)} league(s), "
        f"{len(roster_rows)} roster slots"
    )


if __name__ == "__main__":
    main()
