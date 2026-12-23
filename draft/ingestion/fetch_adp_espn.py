"""Pulls ADP from ESPN's unofficial (undocumented, no-auth) fantasy football
read API -- a 3rd independent live draft pool, alongside Sleeper and FFC.

Confirmed directly: the players list endpoint returns every rostered-ish
player, and for anyone with real draft activity, an `ownership` object
carrying `averageDraftPosition` plus `injuryStatus` and per-format
`draftRanksByRankType`. No auth required (lm-api-reads.fantasy.espn.com is
ESPN's public read-only fantasy host).

    python ingestion/fetch_adp_espn.py
"""

import os

import polars as pl
import requests
from dotenv import load_dotenv

from bq_helpers import load_dataframe

load_dotenv()

ESPN_PLAYERS_URL = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}/players"
POSITION_MAP = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "DEF"}


def fetch_players(season: int) -> list[dict]:
    resp = requests.get(
        ESPN_PLAYERS_URL.format(season=season),
        params={"scoringPeriodId": 0, "view": "kona_player_info"},
        headers={
            "X-Fantasy-Filter": (
                '{"players":{"filterSlotIds":{"value":[0,2,4,6,17,16]},'
                '"filterStatsForTopScoringPeriodIds":{"value":2}}}'
            )
        },
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()


def main():
    season = int(os.environ["CURRENT_SEASON"])
    players = fetch_players(season)
    rows = []
    for p in players:
        ownership = p.get("ownership") or {}
        adp = ownership.get("averageDraftPosition")
        if adp is None:
            continue  # no real draft activity for this player yet
        rows.append({
            "season": season,
            "full_name": p.get("fullName"),
            "position": POSITION_MAP.get(p.get("defaultPositionId")),
            "adp_espn": adp,
            "percent_owned": ownership.get("percentOwned"),
            "injury_status_espn": p.get("injuryStatus"),
        })
    row_count = load_dataframe(pl.DataFrame(rows), "raw_adp_espn")
    print(f"Loaded {row_count} ESPN ADP rows for {season}")


if __name__ == "__main__":
    main()
