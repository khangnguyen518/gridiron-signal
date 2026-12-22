"""Loads JuiceBoxOne's community draft-values sheet (a periodically-updated
Google Sheet the user maintains their own copy of -- see README) into
ff_raw.raw_community_rankings.

This isn't a live API: there's no unauthenticated way for a standalone
script to pull a specific Google Sheet, so the workflow is manual --
File > Download > Microsoft Excel (.xlsx) from your copy of the sheet, save
it to ingestion/manual_data/community_rankings.xlsx (overwriting the old
one), then re-run this script. Full truncate-reload each run, matching how
the rest of this project treats "current" reference data.

    python ingestion/load_community_rankings.py
"""

import os
from pathlib import Path

import pandas as pd
import polars as pl
from dotenv import load_dotenv

from bq_helpers import load_dataframe

load_dotenv()

SHEET_NAME = "ALL PPR Drafts"
DEFAULT_PATH = Path(__file__).parent / "manual_data" / "community_rankings.xlsx"

# Renamed from the sheet's own headers. The general "ADP" column is dropped
# on purpose -- Sleeper's and FantasyFootballCalculator's ADP already cover
# that (fct_draft_board.adp_consensus); this sheet earns its place for the
# platform-specific ranks (esp. Yahoo, which neither other source has) and
# the Landmine risk score.
COLUMN_MAP = {
    "Name": "full_name",
    "Team": "team",
    "BYE": "bye_week",
    "Pos": "position",
    "FantasyPros": "rank_fantasypros",
    "ESPN PPR": "rank_espn",
    "Sleeper PPR": "rank_sleeper_community",
    "Y PPR": "rank_yahoo",
    "Average": "rank_average",
    "AVGvFP": "avg_vs_fantasypros",
    "Landmine": "landmine_score",
    "Round": "draft_round",
    "Pick": "draft_pick",
}


def main(path: Path = DEFAULT_PATH):
    season = int(os.environ["CURRENT_SEASON"])
    df = pd.read_excel(path, sheet_name=SHEET_NAME, header=0)
    df = df[[c for c in COLUMN_MAP if c in df.columns]].rename(columns=COLUMN_MAP)
    # BYE (and occasionally others) mix real numbers with a literal "-"
    # placeholder for players without a settled bye week yet -- coerce so
    # pyarrow doesn't choke converting the column.
    for col in df.columns:
        if col not in ("full_name", "team", "position"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df["season"] = season
    row_count = load_dataframe(pl.from_pandas(df), "raw_community_rankings")
    print(f"Loaded {row_count} community-ranking rows for {season} from {path}")


if __name__ == "__main__":
    main()
