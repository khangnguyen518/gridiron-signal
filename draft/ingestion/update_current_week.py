"""Incremental refresh for the live season: re-fetches all weeks of
CURRENT_SEASON (stats + projections) and reloads just that season's
partition. Re-run this weekly during the season -- refetching all 18 weeks
each time (rather than tracking "current week") is simplest and still only
~36 requests, a few seconds of work.

    python ingestion/update_current_week.py
"""

import os

from dotenv import load_dotenv

import backfill_projections
import backfill_stats

load_dotenv()


def main():
    season = int(os.environ["CURRENT_SEASON"])
    os.environ["BACKFILL_STATS_START_SEASON"] = str(season)
    os.environ["BACKFILL_STATS_END_SEASON"] = str(season)
    os.environ["BACKFILL_PROJECTIONS_START_SEASON"] = str(season)
    os.environ["BACKFILL_PROJECTIONS_END_SEASON"] = str(season)
    backfill_stats.main()
    backfill_projections.main()


if __name__ == "__main__":
    main()
