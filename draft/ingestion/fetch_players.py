"""One-time/daily: pull the full Sleeper player dimension and load it into
ff_raw.raw_players. Sleeper asks this endpoint be hit at most once/day.

    python ingestion/fetch_players.py
"""

import polars as pl

from bq_helpers import load_dataframe
from sleeper_client import get_players

FANTASY_RELEVANT_POSITIONS = {"QB", "RB", "WR", "TE", "K", "DEF"}


def main():
    players = get_players()
    rows = []
    for player_id, p in players.items():
        if not p or p.get("position") not in FANTASY_RELEVANT_POSITIONS:
            continue
        rows.append({
            "player_id": player_id,
            "full_name": p.get("full_name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip(),
            "position": p.get("position"),
            "team": p.get("team"),
            "status": p.get("status"),
            "years_exp": p.get("years_exp"),
            "active": p.get("active"),
            "depth_chart_position": p.get("depth_chart_position"),
            "depth_chart_order": p.get("depth_chart_order"),
            "injury_status": p.get("injury_status"),
            "injury_body_part": p.get("injury_body_part"),
            "injury_notes": p.get("injury_notes"),
        })
    # infer_schema_length=None: scan every row for dtype inference, not just
    # polars' default 100-row sample -- injury_notes is null for most
    # players, so a 100-row sample can easily miss the first real string
    # value (e.g. "Surgery") and infer the column as Null, which then
    # throws once a later row actually has one (confirmed directly).
    df = pl.DataFrame(rows, infer_schema_length=None)
    row_count = load_dataframe(df, "raw_players")
    print(f"Loaded {row_count} fantasy-relevant players into ff_raw.raw_players")


if __name__ == "__main__":
    main()
