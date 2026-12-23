"""Pulls the NFL schedule for CURRENT_SEASON from ESPN's public (unofficial,
no-auth) scoreboard API and loads it into ff_raw.raw_schedule, one row per
team per week (both sides of each matchup). This is what bye weeks and
"who does my player face next" are derived from -- we don't need this for
past seasons since raw_weekly_matchups (built from Sleeper's own stats
endpoint's "opponent" field) already covers every completed game.

The `dates=<year>` query param is what actually selects the season here --
ESPN's `year` param on this endpoint is a red herring and silently returns
the wrong season (confirmed directly: year=2026 returned Sept 2025 games).

    python ingestion/fetch_schedule.py
"""

import os

import polars as pl
import requests
from dotenv import load_dotenv

from bq_helpers import load_dataframe

load_dotenv()

ESPN_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
WEEKS = range(1, 19)

# ESPN uses "WSH" for Washington; every other team abbreviation lines up
# with Sleeper's own (confirmed by diffing both team lists directly).
ESPN_TO_SLEEPER_TEAM = {"WSH": "WAS"}


def fetch_week(season: int, week: int) -> list[dict]:
    resp = requests.get(
        ESPN_SCOREBOARD,
        params={"seasontype": 2, "week": week, "dates": season},
        timeout=30,
    )
    resp.raise_for_status()
    rows = []
    for event in resp.json().get("events", []):
        competitors = event["competitions"][0]["competitors"]
        teams = [ESPN_TO_SLEEPER_TEAM.get(c["team"]["abbreviation"], c["team"]["abbreviation"]) for c in competitors]
        if len(teams) != 2:
            continue
        game_date = event.get("date")
        # One row per side of the matchup, matching raw_weekly_matchups' shape.
        rows.append({"season": season, "week": week, "team": teams[0], "opponent": teams[1], "game_date": game_date})
        rows.append({"season": season, "week": week, "team": teams[1], "opponent": teams[0], "game_date": game_date})
    return rows


def main():
    season = int(os.environ["CURRENT_SEASON"])
    all_rows = []
    for week in WEEKS:
        all_rows.extend(fetch_week(season, week))
    row_count = load_dataframe(pl.DataFrame(all_rows), "raw_schedule")
    print(f"Loaded {row_count} schedule rows for {season}")


if __name__ == "__main__":
    main()
