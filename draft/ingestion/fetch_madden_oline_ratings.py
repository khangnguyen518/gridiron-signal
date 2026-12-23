"""Pulls team-level offensive line Pass Block / Run Block ratings from
theedgepredictor/nfl-madden-data (github.com/theedgepredictor/nfl-madden-data),
a maintained, freely-hosted GitHub dataset of Madden player ratings,
2001-present -- one Parquet file per season at
data/madden/dataset/{season}.parquet, no auth, no scraping/bot-blocking risk
(plain file download).

This replaces an earlier version of this script that scraped
maddenratings.com directly. That approach worked when first verified but
maddenratings.com's Cloudflare protection later started blocking every
non-homepage request outright (confirmed directly, a week apart) -- rather
than work around a small site's anti-bot protection, this GitHub dataset
turned out to have the same underlying data (Madden's own player ratings)
in a cleaner, more reliable form. Bonus: because it's one file per season
back to 2001, this also makes an O-line-quality feature backtestable across
history, unlike the maddenratings.com approach which was confirmed to only
expose current-edition sub-attributes.

We only need TEAM-level averages (not a per-player match onto Sleeper's
player_id), which sidesteps the name-matching problem entirely that every
other 3rd-party source in this project needs (see int_ffc_adp_matched.sql
etc.) -- we just group by team, which already uses the same abbreviation
convention as Sleeper (confirmed directly, no translation needed unlike
ESPN's schedule API).

The dataset's `position` column collapses all O-line spots (LT/LG/C/RG/RT)
into a single "OL" category -- no per-slot starter/backup flag either. This
script pulls every OL-position player per team per season; identifying the
5 likely starters (highest Overall Rating per team) is done in dbt
(int_madden_oline_starters.sql), consistent with keeping ingestion dumb and
business logic in dbt.

The most recent season file available may lag the actual current season by
up to a year -- the source repo's own update workflow only runs a few times
in August/September (when a new Madden edition typically releases each
year) -- fct_draft_board's join picks whatever the max available season is
rather than assuming it matches CURRENT_SEASON.

    python ingestion/fetch_madden_oline_ratings.py
"""

import io

import polars as pl
import requests

from bq_helpers import load_dataframe

DATASET_URL_TEMPLATE = (
    "https://raw.githubusercontent.com/theedgepredictor/nfl-madden-data"
    "/main/data/madden/dataset/{season}.parquet"
)
# The repo's own workflow only updates a few times a year (Aug/Sept, when a
# new Madden edition usually drops) -- walk backward from a couple of
# seasons out and use whichever is the newest file that actually exists,
# rather than hardcoding one season and having this silently go stale.
CANDIDATE_SEASONS = range(2027, 2017, -1)


def fetch_latest_season() -> tuple[int, pl.DataFrame]:
    for season in CANDIDATE_SEASONS:
        resp = requests.get(DATASET_URL_TEMPLATE.format(season=season), timeout=30)
        if resp.status_code == 200:
            df = pl.read_parquet(io.BytesIO(resp.content))
            return season, df
    raise RuntimeError(f"No Madden dataset file found for any season in {list(CANDIDATE_SEASONS)}")


def main():
    season, df = fetch_latest_season()
    ol = df.filter(pl.col("position") == "OL").select(
        pl.col("season"),
        pl.col("team"),
        pl.col("fullname").alias("player_name"),
        pl.col("overallrating").alias("overall_rating"),
        pl.col("passblocking").alias("pass_block_rating"),
        pl.col("runblocking").alias("run_block_rating"),
    )
    row_count = load_dataframe(ol, "raw_madden_oline_ratings")
    print(f"Loaded {row_count} O-line player rows for Madden dataset season {season}")


if __name__ == "__main__":
    main()
