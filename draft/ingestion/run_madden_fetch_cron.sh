#!/bin/bash
# cron has a bare PATH, so uv must be put on it.
# Wrapper for the Aug 21 cron entry -- see crontab entry added via
# `crontab -e`. Runs the Madden O-line ratings fetch using this project's
# uv env and .env (a cloud-scheduled routine can't do this: the BigQuery service-account keyfile GOOGLE_APPLICATION_CREDENTIALS
# points to is local-only and shouldn't be copied into a cloud sandbox).
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
cd "$(dirname "$0")" || exit 1
set -a
source ../.env
set +a
uv run --group draft python fetch_madden_oline_ratings.py
