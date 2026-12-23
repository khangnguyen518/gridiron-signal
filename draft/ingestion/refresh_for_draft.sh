#!/bin/bash
# Draft-day data refresh -- run automatically by the dashboard's Live Draft
# tab the moment it detects the draft has actually started (status
# transitions away from "pre_draft"), so the board reflects the freshest
# ADP/injury/projection data right before you're picking.
#
# Only refreshes sources that plausibly change day-to-day -- NOT the
# multi-year historical backfills (backfill_stats.py / backfill_projections.py
# for 2018-2025), which never change and would just waste the time this
# needs to finish before the draft board matters.
set -e
cd "$(dirname "$0")"
set -a
source ../.env
set +a

uv run --group draft python fetch_players.py
uv run --group draft python fetch_adp_ffc.py
uv run --group draft python fetch_adp_espn.py
uv run --group draft python update_current_week.py
uv run --group draft python fetch_madden_oline_ratings.py

cd ..
uv run --group draft dbt build --project-dir . --profiles-dir ~/.dbt
