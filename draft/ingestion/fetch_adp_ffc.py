"""Pulls consensus ADP from fantasyfootballcalculator.com's free, keyless
public API -- a second, independent draft pool from Sleeper's own ADP, for
comparison. No auth, no rate-limit documented; this is a small, infrequent
pull (one JSON response) so no retry/backoff needed beyond requests' defaults.

    python ingestion/fetch_adp_ffc.py
"""

import os

import polars as pl
import requests
from dotenv import load_dotenv

from bq_helpers import load_dataframe

load_dotenv()

FFC_BASE = "https://fantasyfootballcalculator.com/api/v1/adp"


def fetch(fmt: str, teams: int, season: int) -> list[dict]:
    resp = requests.get(f"{FFC_BASE}/{fmt}", params={"teams": teams, "year": season}, timeout=30)
    resp.raise_for_status()
    return resp.json()["players"]


def main():
    season = int(os.environ["CURRENT_SEASON"])
    players = fetch("ppr", teams=10, season=season)
    rows = [{
        "season": season,
        "name": p["name"],
        "position": p["position"],
        "team": p["team"],
        "adp": p["adp"],
        "times_drafted": p["times_drafted"],
    } for p in players]
    row_count = load_dataframe(pl.DataFrame(rows), "raw_adp_ffc")
    print(f"Loaded {row_count} FantasyFootballCalculator ADP rows for {season}")


if __name__ == "__main__":
    main()
