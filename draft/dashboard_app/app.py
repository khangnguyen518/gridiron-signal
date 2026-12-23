import datetime
import os
import subprocess
import threading

from google.cloud import bigquery
import pandas as pd
import plotly.graph_objects as go
import requests
import dash
import flask
from dash import ALL, ctx, dcc, html
from dash.dependencies import Input, Output, State
from dotenv import load_dotenv

from nfl_model import config as nflm_config, draft_odds

import ui

load_dotenv()

PROJECT = "gen-lang-client-0525946386"
DATASET = "ff_marts"
CURRENT_SEASON = 2026

SLEEPER_BASE = "https://api.sleeper.app"
LEAGUE_ID = os.environ["SLEEPER_LEAGUE_IDS"].split(",")[0].strip()

client = bigquery.Client()


def load(table):
    return client.query(f"SELECT * FROM `{PROJECT}.{DATASET}.{table}`").to_dataframe()


def fetch_current_draft_id():
    """Resolves once at startup, not per poll -- a league's draft_id doesn't
    change during a season, only the picks inside it do. Picks the draft
    matching CURRENT_SEASON in case a league ever has more than one
    (e.g. straddling a season transition)."""
    try:
        resp = requests.get(f"{SLEEPER_BASE}/v1/league/{LEAGUE_ID}/drafts", timeout=15)
        resp.raise_for_status()
        drafts = resp.json()
    except requests.RequestException as e:
        print(f"[live draft] couldn't fetch league drafts: {e}")
        return None
    season_drafts = [d for d in drafts if d.get("season") == str(CURRENT_SEASON)]
    return season_drafts[0]["draft_id"] if season_drafts else None


def fetch_draft_picks(draft_id):
    """Called every dcc.Interval tick during a live draft -- wrapped so a
    transient network blip just skips that tick (returns None, callback
    keeps last-known picks) instead of crashing the running server."""
    if not draft_id:
        return []
    try:
        resp = requests.get(f"{SLEEPER_BASE}/v1/draft/{draft_id}/picks", timeout=15)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as e:
        print(f"[live draft] couldn't fetch picks: {e}")
        return None


def fetch_draft_meta(draft_id):
    """Polled on the slow draft-status-interval (60s) -- separate from
    fetch_draft_picks, which only starts firing (at 5s cadence) once this
    detects the draft has actually gone live. A single small object, so
    polling it for days before the draft starts is cheap."""
    if not draft_id:
        return None
    try:
        resp = requests.get(f"{SLEEPER_BASE}/v1/draft/{draft_id}", timeout=15)
        resp.raise_for_status()
        data = resp.json()
        return {"status": data.get("status"), "start_time": data.get("start_time")}
    except requests.RequestException as e:
        print(f"[live draft] couldn't fetch draft meta: {e}")
        return None


def _format_start_time(start_time_ms):
    if not start_time_ms:
        return "an unscheduled time"
    dt = datetime.datetime.fromtimestamp(start_time_ms / 1000)
    return dt.strftime("%a %b %-d, %Y %-I:%M %p")


DRAFT_ID = fetch_current_draft_id()

# Mutable across threads: the status-check callback (main thread) reads
# these, the background refresh thread it kicks off writes them. Plain dict
# cells rather than bare module globals so the background thread can flip a
# field without needing a `global` rebind -- and simple attribute/item
# assignment is atomic enough in CPython for this single-writer use (only
# _run_draft_day_refresh ever sets these; nothing else races it).
_draft_refresh_state = {"in_progress": False, "done": False}


# Draft odds (nfl_model.draft_odds, decision 0025). The setup takes a few
# seconds (past drafts, ADP), so it runs once, on the first live update; a
# failure is not kept, so the next pick tries again. The lock stops two
# 5s ticks from both running it.
_odds_ready = {"draft": None}
_odds_lock = threading.Lock()


def _league_draft():
    with _odds_lock:
        if _odds_ready["draft"] is None:
            _odds_ready["draft"] = draft_odds.prepare(LEAGUE_ID)
        return _odds_ready["draft"]


def _team_options():
    try:
        return sorted(draft_odds.team_names(LEAGUE_ID), key=str.lower)
    except requests.RequestException as e:
        print(f"[draft odds] couldn't fetch the league's teams: {e}")
        return []


TEAM_OPTIONS = _team_options()
MY_TEAM = next((t for t in TEAM_OPTIONS if t.lower() == (nflm_config.SLEEPER_USERNAME or "").lower()), None)


NUMERIC_COLS = [
    "actual_points", "projected_points", "projected_points_per_game",
    "weeks_projected", "points_diff", "games_played",
    "rush_att", "rec_tgt", "receptions", "pass_att", "rush_yd", "rush_yards_per_att",
    "rush_td", "rush_red_zone_att", "rec_yd", "rec_yards_per_target", "rec_td",
    "pass_yd", "pass_td", "snap_share", "total_actual_points", "total_projected_points",
    "points_per_game", "points_stddev", "positional_rank", "position_rank",
    "position_tier", "last_season_total_points", "last_season_points_per_game",
    "last_season_projected_points_per_game", "last_season_avg_pts_vs_projected",
    "avg_adp", "avg_rank",
    "games", "total_points_allowed", "avg_points_allowed_per_game",
    "difficulty_rank", "depth_chart_order", "trailing_snap_share_avg", "trailing_games_used",
    "bye_week", "season_sos_avg_points_allowed", "season_sos_rank",
    "season_sos_opponents_matched", "recent_team_games", "recent_games_missed", "injury_rate",
    "landmine_score", "espn_percent_owned", "last_season_games_played",
    "oline_ratings_season", "oline_avg_pass_block", "oline_avg_run_block",
    "vorp_replacement_points", "vorp",
]


def clean_numeric(df):
    """Casts BigQuery's nullable Int64/object columns to plain float64 --
    fixes DataTable's native sort silently falling back to lexicographic
    order on some nullable-dtype/NaN-mixed columns (e.g. ADP)."""
    for col in NUMERIC_COLS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def round2(df):
    """Rounds every float column to 2 decimals for display."""
    for col in df.columns:
        if pd.api.types.is_float_dtype(df[col]):
            df[col] = df[col].round(2)
    return df


draft_board = round2(clean_numeric(load("fct_draft_board")))
player_week = round2(clean_numeric(load("fct_player_week")))
player_season = round2(clean_numeric(load("fct_player_season")))
defense_vs_position = round2(clean_numeric(load("fct_defense_vs_position")))


def load_season_teams():
    """The team or teams each player played for in a season, in order, like "CAR/SF". The marts hold
    today's team for every season; the weekly matchups hold the real one."""
    rows = client.query(f"""
        SELECT player_id, season, m.team
        FROM `{PROJECT}.{DATASET}.stg_weekly_matchups` AS m
        INNER JOIN `{PROJECT}.{DATASET}.fct_player_week` AS w USING (player_id, season, week)
        WHERE w.actual_points IS NOT NULL
        GROUP BY player_id, season, m.team
        ORDER BY player_id, season, MIN(week)
    """).to_dataframe()
    return rows.groupby(["player_id", "season"])["team"].agg("/".join).to_dict()


SEASON_TEAMS = load_season_teams()


def _compute_tier_summary(board_df):
    """Tier composition (which players belong to which tier, and the PPG
    range each tier spans) is fixed for the season -- only WHICH of those
    players are still available changes live during the draft. Factored out
    so both the initial load and the post-refresh reload (see
    _run_draft_day_refresh) share the same logic."""
    return (
        board_df.groupby(["position", "position_tier"], as_index=False)
        .agg(tier_min_ppg=("projected_points", "min"), tier_max_ppg=("projected_points", "max"), tier_total=("player_id", "count"))
        .sort_values(["position", "position_tier"])
    )


TIER_SUMMARY = _compute_tier_summary(draft_board)

INGESTION_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ingestion")


def _run_draft_day_refresh():
    """Runs once, in a background thread, the moment the status-check
    callback sees the draft go live (pre_draft -> drafting) -- re-pulls only
    the sources that plausibly change day-to-day (injury status, ADP,
    current-week projections, Madden O-line) and rebuilds the marts, then
    swaps the running process's in-memory draft_board/TIER_SUMMARY for the
    refreshed data. Runs in a thread (not inline in the callback) so the
    ~30-60s it takes doesn't block the Dash server from serving other
    requests. On failure, leaves `done` False so the next 60s status tick
    retries rather than silently giving up for the rest of the draft."""
    global draft_board, TIER_SUMMARY
    _draft_refresh_state["in_progress"] = True
    print("[live draft] draft is starting -- refreshing draft-day data...")
    try:
        result = subprocess.run(
            ["bash", "refresh_for_draft.sh"],
            cwd=INGESTION_DIR,
            capture_output=True, text=True, timeout=900,
        )
        print(result.stdout[-4000:])
        # dbt-core in this environment has a known benign bug: after a
        # fully successful build (all tests pass), its own post-run
        # telemetry event crashes on a protobuf API mismatch
        # (MessageToJson() got an unexpected keyword argument
        # 'including_default_value_fields'), which makes the dbt CLI
        # process exit nonzero even though the build itself is fine --
        # confirmed directly against a live draft (BigQuery's table
        # modified-timestamp and row count showed a real successful
        # rebuild even though returncode was 1, which was silently
        # skipping the reload below and re-triggering a full ~2min re-run
        # every ~60s for the rest of the draft). Trust returncode==0, OR
        # dbt's own printed summary showing zero errors -- don't trust
        # the exit code alone.
        build_ok = result.returncode == 0 or ("Completed successfully" in result.stdout and "ERROR=0" in result.stdout)
        if not build_ok:
            print(f"[live draft] refresh_for_draft.sh FAILED (exit {result.returncode}):\n{result.stderr[-4000:]}")
            return
        draft_board = round2(clean_numeric(load("fct_draft_board")))
        TIER_SUMMARY = _compute_tier_summary(draft_board)
        _draft_refresh_state["done"] = True
        print("[live draft] draft board reloaded with fresh data.")
    except Exception as e:
        print(f"[live draft] refresh failed: {e}")
    finally:
        _draft_refresh_state["in_progress"] = False


POSITIONS = ui.order_positions(draft_board["position"].dropna().unique().tolist())
SEASONS = sorted(player_week["season"].dropna().unique().astype(int).tolist())
PAST_SEASONS = [s for s in SEASONS if s < CURRENT_SEASON][-5:]
PLAYER_OPTIONS = sorted(player_week["full_name"].dropna().unique().tolist())
DEFENSE_POSITIONS = sorted(defense_vs_position["position"].dropna().unique().tolist())
DEFENSE_SEASONS = sorted(defense_vs_position["season"].dropna().unique().astype(int).tolist())

# The NFL expanded from a 17-week to an 18-week regular season starting in
# 2021, so "the last game of the season" isn't a fixed week number --
# derive it per season from games actually played (actual_points not null,
# so an in-progress season's not-yet-played future weeks don't skew this
# to a projected week 18 that hasn't happened).
SEASON_MAX_WEEK = (
    player_week[player_week["actual_points"].notna()]
    .groupby("season")["week"].max()
)
if CURRENT_SEASON not in SEASON_MAX_WEEK.index:
    # The current season has zero played games (actual_points is null for
    # all of it pre-draft/early-season), so it can't appear in the
    # actual_points-based groupby above -- without this, mapping a 2026 row
    # through SEASON_MAX_WEEK returns NaN, and `week != NaN` is True for
    # every row in pandas, silently making "ignore last game" a no-op for
    # the current season's projections. Every season since 2021 runs 18
    # weeks, and CURRENT_SEASON is well past that expansion.
    SEASON_MAX_WEEK.loc[CURRENT_SEASON] = 18


def compute_season_stats(pw, exclude_last_game=False):
    """Recomputes fct_player_season's aggregation live from the in-memory
    fct_player_week frame, optionally dropping each season's last game --
    lets the "ignore last game" toggle work without a dbt rebuild (the
    final week is frequently a rested-starters/meaningless-game week once
    playoff seeding is locked)."""
    if exclude_last_game:
        d = pw[pw["week"] != pw["season"].map(SEASON_MAX_WEEK)]
    else:
        d = pw
    d = d.copy()
    # Restricted to weeks actually played (actual_points not null), not
    # every week with *any* projection -- Sleeper still returns a
    # projected_points row for players who never suited up that week
    # (inactive, practice squad, etc.), so summing every projected week
    # would inflate this relative to games_played and unfairly tank
    # points_per_game - projected-per-game comparisons for bench-heavy
    # players. Same fix as fct_player_season.sql's total_projected_points.
    d["projected_points_if_played"] = d["projected_points"].where(d["actual_points"].notna())
    g = d.groupby(["player_id", "season", "league_id"], as_index=False).agg(
        full_name=("full_name", "first"),
        position=("position", "first"),
        team=("team", "first"),
        games_played=("actual_points", "count"),
        total_actual_points=("actual_points", "sum"),
        total_projected_points=("projected_points_if_played", "sum"),
    )
    std = d.groupby(["player_id", "season", "league_id"])["actual_points"].std()
    g = g.merge(std.rename("points_stddev"), on=["player_id", "season", "league_id"], how="left")
    # .replace(0, pd.NA) silently upcasts an int64 column to `object` dtype
    # (pd.NA doesn't fit in int64) -- round2() only rounds recognized float
    # dtypes, so an object-dtype column of plain floats sailed through
    # unrounded. float('nan') keeps this a proper float64 column throughout.
    games_played_safe = g["games_played"].astype(float).replace(0, float("nan"))
    g["points_per_game"] = g["total_actual_points"] / games_played_safe
    g["positional_rank"] = g.groupby(["season", "position"])["total_actual_points"].rank(
        ascending=False, method="min"
    )
    keys = zip(g["player_id"], g["season"])
    g["team"] = [SEASON_TEAMS.get(k, now) for k, now in zip(keys, g["team"])]
    return round2(g)


LAST_SEASON_COLS = [
    "last_season_total_points", "last_season_points_per_game", "last_season_points_stddev",
    "last_season_projected_points_per_game", "last_season_avg_pts_vs_projected",
]
CURRENT_SEASON_PROJ_COLS = ["projected_points_per_game", "weeks_projected"]
TRAILING_SNAP_COLS = ["trailing_snap_share_avg", "trailing_games_used"]


def compute_trailing_snap_share(exclude_last_game, n=4):
    """Mirrors int_trailing_snap_share.sql's logic (most recent n games
    with real snap_share, regardless of season boundary) in pandas, so the
    "ignore last game" toggle can drop each season's last week from the
    eligible pool before picking the trailing n -- the dbt version always
    includes every week, same gap the last_season_*/projected_points_*
    columns had before this function existed."""
    d = player_week[player_week["snap_share"].notna()]
    if exclude_last_game:
        d = d[d["week"] != d["season"].map(SEASON_MAX_WEEK)]
    d = d.sort_values(["player_id", "season", "week"], ascending=[True, False, False])
    recent = d[d.groupby("player_id").cumcount() < n]
    return recent.groupby("player_id", as_index=False).agg(
        trailing_snap_share_avg=("snap_share", "mean"),
        trailing_games_used=("snap_share", "count"),
    )


def apply_ignore_last_game(dff, exclude_last_game):
    """fct_draft_board's last_season_*, projected_points_*, and
    trailing_snap_share_* columns all come from static dbt marts that
    always include every week -- doesn't respect the "ignore last game"
    toggle the way Season Stats/Drill-Down do (those recompute live from
    fct_player_week instead). When the toggle is on, recomputes the prior
    season's (CURRENT_SEASON - 1) reference stats, the current season's
    (CURRENT_SEASON) projection aggregates, AND the trailing snap-share
    window live here and swaps them in, so every "ignore last game" toggle
    in the app behaves consistently."""
    if not exclude_last_game:
        return dff

    last_season_pw = player_week[player_week["season"] == CURRENT_SEASON - 1]
    last_stats = compute_season_stats(last_season_pw, exclude_last_game=True)
    games_safe = last_stats["games_played"].astype(float).replace(0, float("nan"))
    last_stats["last_season_projected_points_per_game"] = last_stats["total_projected_points"] / games_safe
    last_stats["last_season_avg_pts_vs_projected"] = (
        last_stats["points_per_game"] - last_stats["last_season_projected_points_per_game"]
    )
    last_stats = last_stats.rename(columns={
        "total_actual_points": "last_season_total_points",
        "points_per_game": "last_season_points_per_game",
        "points_stddev": "last_season_points_stddev",
    })[["player_id"] + LAST_SEASON_COLS]

    current_pw = player_week[
        (player_week["season"] == CURRENT_SEASON)
        & (player_week["week"] != SEASON_MAX_WEEK.get(CURRENT_SEASON))
        & player_week["projected_points"].notna()
    ]
    proj_stats = current_pw.groupby("player_id", as_index=False).agg(
        projected_points_per_game=("projected_points", "mean"),
        weeks_projected=("projected_points", "count"),
    )

    snap_stats = compute_trailing_snap_share(exclude_last_game=True)

    dff = dff.drop(columns=LAST_SEASON_COLS + CURRENT_SEASON_PROJ_COLS + TRAILING_SNAP_COLS)
    dff = dff.merge(last_stats, on="player_id", how="left")
    dff = dff.merge(proj_stats, on="player_id", how="left")
    dff = dff.merge(snap_stats, on="player_id", how="left")
    # Same fallback fct_draft_board.sql applies at build time: use the
    # (now toggle-aware) current-season projection, else the (now
    # toggle-aware) prior-season points-per-game.
    dff["projected_points"] = dff["projected_points_per_game"].fillna(dff["last_season_points_per_game"])
    return round2(dff)


BOARD_VIEWS = ui.board_columns(CURRENT_SEASON - 1)
IGNORE_LABEL = "Leave out each season's last game"

app = dash.Dash(__name__, title="Draft helper")
app.index_string = """<!DOCTYPE html>
<html lang="en">
    <head>
        {%metas%}
        <title>{%title%}</title>
        <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400..700&display=swap">
        {%favicon%}
        {%css%}
    </head>
    <body>
        {%app_entry%}
        <footer>
            {%config%}
            {%scripts%}
            {%renderer%}
        </footer>
    </body>
</html>"""

# ---------------------------------------------------------------- Draft Board
draft_board_tab = html.Div(className="stack", children=[
    ui.card(
        html.Div(className="filters", children=[
            ui.position_chips("db-position", POSITIONS),
            ui.field("Columns", ui.chips("db-view", list(BOARD_VIEWS), "Value")),
            ui.check("db-ignore-last-game", IGNORE_LABEL, "ignore"),
        ]),
        ui.table("db-table", BOARD_VIEWS["Value"], links=True, page_size=25,
                 sort_by=[{"column_id": "avg_adp", "direction": "asc"}],
                 conditional=[{"if": {"column_id": "injury_status"}, "color": "var(--low)"}]),
        ui.glossary(BOARD_VIEWS["Everything"]),
    ),
])


@app.callback(Output("db-table", "columns"), Input("db-view", "value"))
def update_board_view(view):
    return BOARD_VIEWS.get(view, BOARD_VIEWS["Value"])


@app.callback(
    Output("db-table", "data"),
    [Input("db-position", "value"), Input("db-ignore-last-game", "value")],
)
def update_draft_board(position, ignore_last_game):
    dff = draft_board[draft_board["position"].isin(ui.positions_for(position, POSITIONS))].copy()
    dff = apply_ignore_last_game(dff, "ignore" in (ignore_last_game or []))
    # "WR23"-style display for the Pos Rank column -- position_rank itself
    # (used for sorting below) stays numeric; this is a separate
    # display-only column since Dash DataTable columns hold one value each.
    dff["position_rank_display"] = dff["position"] + dff["position_rank"].astype(int).astype(str)
    # Default draft-board order is average ADP (of whichever sources matched
    # a player), not position groupings -- reads like an actual cheat sheet.
    # Sleeper's sentinel for "no real ADP yet" is a large placeholder value
    # (999/1000), which naturally sorts to the bottom here, exactly where
    # those players belong.
    return dff.sort_values(["avg_adp", "position_rank"], na_position="last").to_dict("records")


@app.callback(
    [Output("tabs", "value"), Output("dd-player-dropdown", "value"), Output("dd-season-dropdown", "value")],
    Input("db-table", "active_cell"),
    [State("db-table", "derived_virtual_data"), State("db-table", "data")],
    prevent_initial_call=True,
)
def navigate_to_drilldown(active_cell, virtual_data, raw_data):
    if not active_cell or active_cell["column_id"] != "full_name":
        raise dash.exceptions.PreventUpdate
    # active_cell["row"] indexes into the currently *displayed* (sorted/
    # filtered) row order, not db-table's underlying `data` prop, which
    # stays in its original order regardless of client-side sort/filter --
    # reading from `data` here was the bug (clicking the row showing
    # "Jahmyr Gibbs" after sorting could resolve to whichever player
    # originally sat at that index, e.g. a team defense). derived_virtual_data
    # mirrors what's actually on screen; it's None until the user has
    # sorted/filtered at least once, so fall back to `data` before that.
    rows = virtual_data if virtual_data is not None else raw_data
    player_name = rows[active_cell["row"]]["full_name"]
    return _navigate_to_player(player_name)


# ---------------------------------------------------------------- Draft Tiers
draft_tiers_tab = html.Div(className="stack", children=[
    ui.card(
        html.Div(className="filters", children=[
            ui.field("Position", ui.chips("tiers-position", [*POSITIONS, "Flex"], "RB" if "RB" in POSITIONS else POSITIONS[0])),
        ]),
        html.P(id="tiers-note", className="soft small", style={"margin": "14px 0", "maxWidth": "46em"}),
        html.Div(id="tiers-list"),
    ),
])


@app.callback([Output("tiers-list", "children"), Output("tiers-note", "children")], Input("tiers-position", "value"))
def update_tiers(position):
    note = ("Players in one tier are close to interchangeable, "
            "so the last one left in a tier is the one to worry about.")
    if position == "Flex":
        return (ui.tier_list(ui.flex_tiers(draft_board).head(80)),
                f"The top 80 running backs, receivers and tight ends together, by projected points a game. {note}")
    players = draft_board[draft_board["position"] == position].sort_values("position_rank").head(40)
    return ui.tier_list(players), f"The top 40 by projected points a game. {note}"


# ---------------------------------------------------------- Player Drill-Down
def _default_player():
    """The player drafted earliest, so the tab opens on someone worth looking at."""
    for name in draft_board.sort_values("avg_adp")["full_name"]:
        if name in set(PLAYER_OPTIONS):
            return name
    return PLAYER_OPTIONS[0] if PLAYER_OPTIONS else None


drilldown_tab = html.Div(className="stack", children=[
    ui.card(
        html.Div(className="filters", children=[
            ui.field("Player", dcc.Dropdown(
                id="dd-player-dropdown", options=[{"label": p, "value": p} for p in PLAYER_OPTIONS],
                value=_default_player(), clearable=False), "grow"),
            # Opens on 2025, the last completed season, so the chart starts with real games.
            ui.field("Season", dcc.Dropdown(
                id="dd-season-dropdown", options=[{"label": s, "value": s} for s in SEASONS],
                value=2025 if 2025 in SEASONS else (SEASONS[-1] if SEASONS else None), clearable=False)),
            ui.check("dd-ignore-last-game", IGNORE_LABEL, "ignore"),
        ]),
        html.Div(id="dd-player-info", style={"marginTop": "22px"}),
    ),
    ui.card(ui.graph("dd-graph"), title="Points by week"),
    html.Div(className="two", children=[
        ui.card(ui.graph("dd-ppg-by-season-graph", 260), title="Points a game by season"),
        ui.card(ui.graph("dd-total-by-season-graph", 260), title="Total points by season"),
    ]),
    ui.card(
        ui.table("dd-table", [
            {"name": n, "id": c, "type": "numeric", **({"format": {"specifier": s}} if s else {})} for n, c, s in [
                ("Week", "week", ""), ("Points", "actual_points", ".1f"), ("Projected", "projected_points", ".1f"),
                ("Carries", "rush_att", ""), ("Rush yds", "rush_yd", ""), ("Rush TD", "rush_td", ""),
                ("Targets", "rec_tgt", ""), ("Catches", "receptions", ""), ("Rec yds", "rec_yd", ""),
                ("Rec TD", "rec_td", ""), ("Pass att", "pass_att", ""), ("Pass yds", "pass_yd", ""),
                ("Pass TD", "pass_td", ""), ("Snaps", "snap_share", ".0%"),
            ]
        ], page_size=20, help={"projected_points": "Sleeper's projection for that week, in your league's scoring."}),
        title="Week by week",
    ),
    ui.card(
        ui.table("dd-season-stats-table", [
            {"name": "Season", "id": "season"}, {"name": "Team", "id": "team"},
            *({"name": n, "id": c, "type": "numeric", "format": {"specifier": s}} for n, c, s in [
                ("Games", "games_played", ".0f"), ("Total", "total_actual_points", ".1f"),
                ("PPG", "points_per_game", ".1f"), ("Swing", "points_stddev", ".1f"),
            ]),
        ], page_size=10),
        title="Season by season",
    ),
])


@app.callback(
    [Output("dd-graph", "figure"), Output("dd-table", "data")],
    [Input("dd-player-dropdown", "value"), Input("dd-season-dropdown", "value"), Input("dd-ignore-last-game", "value")],
)
def update_drilldown(player_name, season, ignore_last_game):
    dff = player_week[(player_week["full_name"] == player_name) & (player_week["season"] == season)].sort_values("week")
    if "ignore" in (ignore_last_game or []):
        dff = dff[dff["week"] != SEASON_MAX_WEEK.get(season)]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=dff["week"], y=dff["projected_points"], mode="lines", name="Projected",
                             line=dict(color=ui.PROJECTED_COLOR, width=2, dash="dash"), hovertemplate="%{y:.1f}"))
    fig.add_trace(go.Scatter(x=dff["week"], y=dff["actual_points"], mode="lines+markers", name="Actual",
                             line=dict(color=ui.ACTUAL_COLOR, width=2), marker=dict(size=8), hovertemplate="%{y:.1f}"))
    ui.style_figure(fig, hovermode="x unified")
    fig.update_xaxes(title="Week", tick0=1, dtick=1, range=[0.5, SEASON_MAX_WEEK.get(season, 18) + 0.5])
    fig.update_yaxes(rangemode="tozero")
    return fig, round2(dff).to_dict("records")


@app.callback(
    Output("dd-player-info", "children"),
    [Input("dd-player-dropdown", "value"), Input("dd-season-dropdown", "value"), Input("dd-ignore-last-game", "value")],
)
def update_player_info(player_name, season, ignore_last_game):
    rows = player_week[player_week["full_name"] == player_name]
    if rows.empty:
        return ""
    latest = rows.sort_values(["season", "week"]).iloc[-1]
    head = [html.H2(player_name), html.P(f"{latest['position']}, {latest['team']}", className="soft")]
    played = compute_season_stats(rows[rows["season"] == season], exclude_last_game="ignore" in (ignore_last_game or []))
    played = played[played["games_played"] > 0]
    if played.empty:
        return [*head, html.P(f"No games played in {season}.", style={"marginTop": "14px"})]
    s = played.iloc[0]
    items = [("Points a game", f"{s['points_per_game']:.1f}"), ("Total points", f"{s['total_actual_points']:.1f}"),
             ("Games", f"{int(s['games_played'])}")]
    if pd.notna(s["points_stddev"]):
        items.append(("Weekly swing", f"{s['points_stddev']:.1f}"))
    return [*head, ui.stats(items)]


@app.callback(
    Output("dd-season-stats-table", "data"),
    [Input("dd-player-dropdown", "value"), Input("dd-ignore-last-game", "value")],
)
def update_season_stats_table(player_name, ignore_last_game):
    exclude_last_game = "ignore" in (ignore_last_game or [])
    pw = player_week[player_week["full_name"] == player_name]
    stats = compute_season_stats(pw, exclude_last_game=exclude_last_game)
    # games_played == 0 (e.g. the current, not-yet-played season) sums to
    # 0 actual points rather than NaN, so it survives a plain
    # dropna(subset=["total_actual_points"]) as a misleading "0 games, 0
    # points" row -- exclude those explicitly.
    stats = stats[stats["games_played"] > 0].sort_values("season", ascending=False)
    return stats[[
        "season", "team", "games_played", "total_actual_points",
        "points_per_game", "points_stddev",
    ]].to_dict("records")


@app.callback(
    [Output("dd-ppg-by-season-graph", "figure"), Output("dd-total-by-season-graph", "figure")],
    [Input("dd-player-dropdown", "value"), Input("dd-ignore-last-game", "value")],
)
def update_season_trend(player_name, ignore_last_game):
    exclude_last_game = "ignore" in (ignore_last_game or [])
    pw = player_week[player_week["full_name"] == player_name]
    stats = compute_season_stats(pw, exclude_last_game=exclude_last_game)
    stats = stats[stats["season"].isin(PAST_SEASONS)].sort_values("season")

    def bars(col):
        fig = go.Figure(go.Bar(
            x=stats["season"].astype(str), y=stats[col], text=stats[col].map("{:.1f}".format), textposition="outside",
            cliponaxis=False, marker=dict(color=ui.ACTUAL_COLOR, cornerradius=4), width=0.55,
            hovertemplate="%{x}: %{y:.1f}<extra></extra>",
        ))
        ui.style_figure(fig, height=260)
        fig.update_xaxes(type="category")
        fig.update_yaxes(visible=False)
        return fig

    return bars("points_per_game"), bars("total_actual_points")


# -------------------------------------------------------------------- Compare
# Once at startup, since position ranks need every player. player_week does not change while running.
SEASON_STATS = compute_season_stats(player_week)
SEASON_STATS = SEASON_STATS[SEASON_STATS["games_played"] > 0].sort_values("season")
PLAYED_SEASONS = sorted(SEASON_STATS["season"].unique().astype(int).tolist())
MAX_COMPARED = len(ui.COMPARE_STYLES)


def _default_comparison():
    known = set(PLAYER_OPTIONS)
    return [n for n in draft_board.sort_values("avg_adp")["full_name"] if n in known][:2]


compare_tab = html.Div(className="stack", children=[
    ui.card(
        html.Div(className="filters", children=[
            ui.field("Players", dcc.Dropdown(
                id="cmp-players", options=PLAYER_OPTIONS, value=_default_comparison(), multi=True,
                placeholder=f"Pick two to {MAX_COMPARED} players"), "grow"),
            ui.field("Season", dcc.Dropdown(
                id="cmp-season", options=PLAYED_SEASONS[::-1], value=PLAYED_SEASONS[-1], clearable=False)),
        ]),
        html.P(id="cmp-note", className="soft small", style={"margin": "14px 0"}, **{"aria-live": "polite"}),
        html.Div(id="cmp-table"),
    ),
    ui.card(ui.graph("cmp-weeks", 360), title="Points by week"),
    ui.card(ui.graph("cmp-seasons", 320), title="Points a game by season"),
])


@app.callback(
    [Output("cmp-table", "children"), Output("cmp-note", "children"),
     Output("cmp-weeks", "figure"), Output("cmp-seasons", "figure")],
    [Input("cmp-players", "value"), Input("cmp-season", "value")],
)
def update_comparison(names, season):
    names = names or []
    note = "Green is the best of the group, where a best makes sense. Hover a row name for what it means."
    if len(names) < 2:
        note = "Pick at least two players to compare."
    elif len(names) > MAX_COMPARED:
        note = f"Comparing the first {MAX_COMPARED}. Remove one to see the others. {note}"

    players, weekly, yearly = [], go.Figure(), go.Figure()
    for name, (color, symbol, dash_style) in zip(names, ui.COMPARE_STYLES):
        rows = player_week[player_week["full_name"] == name].sort_values(["season", "week"])
        latest = rows.iloc[-1]
        weeks = rows[(rows["season"] == season) & (rows["player_id"] == latest["player_id"])]
        seasons = SEASON_STATS[SEASON_STATS["player_id"] == latest["player_id"]]
        stats = next(iter(seasons[seasons["season"] == season].to_dict("records")), {})
        if stats:
            stats["vs_projection"] = (stats["total_actual_points"] - stats["total_projected_points"]) / stats["games_played"]
            stats["best_week"], stats["worst_week"] = weeks["actual_points"].max(), weeks["actual_points"].min()
        board = next(iter(draft_board[draft_board["player_id"] == latest["player_id"]].to_dict("records")), {})
        if board:
            board["position_rank_display"] = f"{board['position']}{int(board['position_rank'])}"
        players.append({"name": name, "about": latest["position"], "draft": board, "season": stats})

        style = dict(mode="lines+markers", name=name, line=dict(color=color, width=2, dash=dash_style),
                     marker=dict(symbol=symbol, size=8, color=color), hovertemplate="%{y:.1f}")
        # every week and season, so a missed one leaves a gap instead of a line drawn across it
        by_week = weeks.set_index("week")["actual_points"].astype(float).reindex(range(1, 19))
        weekly.add_trace(go.Scatter(x=by_week.index, y=by_week, **style))
        by_season = seasons.set_index("season")["points_per_game"].astype(float).reindex(PLAYED_SEASONS)
        yearly.add_trace(go.Scatter(x=by_season.index, y=by_season, **style))

    ui.style_figure(weekly, height=360, hovermode="x unified", showlegend=True)
    weekly.update_xaxes(title="Week", tick0=1, dtick=1, range=[0.5, SEASON_MAX_WEEK.get(season, 18) + 0.5])
    weekly.update_yaxes(rangemode="tozero")
    ui.style_figure(yearly, height=320, hovermode="x unified", showlegend=True)
    yearly.update_xaxes(tickmode="array", tickvals=PLAYED_SEASONS, tickangle=0,
                        ticktext=[f"'{y % 100}" for y in PLAYED_SEASONS])
    yearly.update_yaxes(rangemode="tozero")
    return (ui.comparison(players, season, CURRENT_SEASON) if players else None), note, weekly, yearly


# --------------------------------------------------------------- Season Stats
season_stats_tab = html.Div(className="stack", children=[
    ui.card(
        html.Div(className="filters", children=[
            ui.field("Season", dcc.Dropdown(
                id="ss-season-dropdown", options=[{"label": s, "value": s} for s in SEASONS],
                value=SEASONS[-2] if len(SEASONS) > 1 else (SEASONS[0] if SEASONS else None), clearable=False)),
            ui.position_chips("ss-position", POSITIONS),
            ui.check("ss-ignore-last-game", IGNORE_LABEL, "ignore"),
        ]),
        ui.table("ss-table", [
            {"name": "Player", "id": "full_name"}, {"name": "Pos", "id": "position"}, {"name": "Team", "id": "team"},
            *({"name": n, "id": c, "type": "numeric", "format": {"specifier": s}} for n, c, s in [
                ("Pos rank", "positional_rank", ".0f"), ("Games", "games_played", ".0f"),
                ("Total", "total_actual_points", ".1f"), ("PPG", "points_per_game", ".1f"),
                ("Swing", "points_stddev", ".1f"),
            ]),
        ], links=True, page_size=25),
    ),
    ui.card(ui.graph("ss-scatter", 460), title="Who beat their projection",
            note="Total points against projected points. Players above the line beat it. "
                 "The three furthest above and below are named."),
])


@app.callback(
    [Output("ss-scatter", "figure"), Output("ss-table", "data")],
    [Input("ss-season-dropdown", "value"), Input("ss-position", "value"), Input("ss-ignore-last-game", "value")],
)
def update_season_stats(season, position, ignore_last_game):
    exclude_last_game = "ignore" in (ignore_last_game or [])
    pw = player_week[player_week["season"] == season]
    dff = compute_season_stats(pw, exclude_last_game=exclude_last_game)
    dff = dff[dff["position"].isin(ui.positions_for(position, POSITIONS))]
    dff = dff.dropna(subset=["total_actual_points"])

    miss = dff["total_actual_points"] - dff["total_projected_points"]
    named = set(miss.nlargest(3).index) | set(miss.nsmallest(3).index)
    fig = go.Figure()
    if not dff.empty:
        lo = float(min(dff["total_projected_points"].min(), dff["total_actual_points"].min()))
        hi = float(max(dff["total_projected_points"].max(), dff["total_actual_points"].max()))
        fig.add_trace(go.Scatter(x=[lo, hi], y=[lo, hi], mode="lines", hoverinfo="skip",
                                 line=dict(dash="dash", width=2, color=ui.GUIDE_COLOR)))
    fig.add_trace(go.Scatter(
        x=dff["total_projected_points"], y=dff["total_actual_points"], mode="markers+text",
        text=[n if i in named else "" for i, n in dff["full_name"].items()], 
        textposition=["top center" if m > 0 else "bottom center" for m in miss],
        customdata=dff[["full_name", "position"]], marker=dict(color=ui.ACTUAL_COLOR, size=8, opacity=0.55),
        hovertemplate="%{customdata[0]}, %{customdata[1]}<br>Actual %{y:.1f}<br>Projected %{x:.1f}<extra></extra>",
    ))
    ui.style_figure(fig, height=460, showlegend=False)
    fig.update_xaxes(title="Projected")
    fig.update_yaxes(title="Actual")

    table = dff.sort_values("total_actual_points", ascending=False).to_dict("records")
    return fig, table


def _navigate_to_player(player_name, season_hint=None):
    """Shared by every "click a player name to drill down" entry point:
    resolves the season to land on (prefer season_hint -- e.g. whichever
    season the click came from) and returns the (tab, player, season) tuple
    every navigation callback outputs.

    Without a season_hint (Draft Board/Draft Tiers clicks), this used to
    fall back to the player's max season with *any* data -- which is
    almost always 2026, since nearly every player already has a 2026
    projection despite zero games played, making every such click land on
    an empty "Actual" chart. Falls back to the player's most recent season
    with real *played* games (actual_points not null) instead, then to
    2025 for a player with no game history at all (e.g. an incoming
    rookie)."""
    player_rows = player_week.loc[player_week["full_name"] == player_name]
    if season_hint is not None and (player_rows["season"] == season_hint).any():
        return "drilldown", player_name, int(season_hint)
    played_seasons = player_rows.loc[player_rows["actual_points"].notna(), "season"]
    if not played_seasons.empty:
        season = int(played_seasons.max())
    else:
        season = 2025 if 2025 in SEASONS else (SEASONS[-1] if SEASONS else None)
    return "drilldown", player_name, season


@app.callback(
    [Output("tabs", "value", allow_duplicate=True),
     Output("dd-player-dropdown", "value", allow_duplicate=True),
     Output("dd-season-dropdown", "value", allow_duplicate=True)],
    Input("ss-table", "active_cell"),
    [State("ss-table", "derived_virtual_data"), State("ss-table", "data"), State("ss-season-dropdown", "value")],
    prevent_initial_call=True,
)
def navigate_to_drilldown_from_season_stats(active_cell, virtual_data, raw_data, season):
    if not active_cell or active_cell["column_id"] != "full_name":
        raise dash.exceptions.PreventUpdate
    rows = virtual_data if virtual_data is not None else raw_data
    player_name = rows[active_cell["row"]]["full_name"]
    return _navigate_to_player(player_name, season_hint=season)


@app.callback(
    [Output("tabs", "value", allow_duplicate=True),
     Output("dd-player-dropdown", "value", allow_duplicate=True),
     Output("dd-season-dropdown", "value", allow_duplicate=True)],
    Input({"type": "tier-player", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def navigate_to_drilldown_from_tiers(clicks):
    # Also fires when a new position's buttons are drawn, with nothing clicked
    if not ctx.triggered_id or not ctx.triggered[0]["value"]:
        raise dash.exceptions.PreventUpdate
    return _navigate_to_player(ctx.triggered_id["index"])


# ------------------------------------------------------------------ Live Draft
LIVE_PLAYER_COLUMNS = [
    {"name": "Player", "id": "full_name"},
    {"name": "Pos", "id": "position_rank_display"},
    {"name": "Team", "id": "team"},
    {"name": "ADP", "id": "avg_adp", "type": "numeric", "format": {"specifier": ".1f"}},
    {"name": "Tier", "id": "position_tier", "type": "numeric"},
    {"name": "Proj PPG", "id": "projected_points", "type": "numeric", "format": {"specifier": ".1f"}},
    {"name": "VORP", "id": "vorp", "type": "numeric", "format": {"specifier": "+.1f"}},
]

live_draft_tab = html.Div(className="stack", children=[
    # Picks poll every 5s, but only WHILE the draft is actually live --
    # starts disabled (pre_draft) and gets flipped on/off by
    # check_draft_status below, which watches draft-status-interval (a much
    # slower 60s check of the draft's status/start_time, active the whole
    # time so it can catch the pre_draft -> drafting transition whenever it
    # happens, days out or minutes out).
    dcc.Interval(id="live-interval", interval=5000, n_intervals=0, disabled=True),
    dcc.Interval(id="draft-status-interval", interval=60000, n_intervals=0),
    dcc.Store(id="live-picks-store"),
    dcc.Store(id="draft-meta-store"),
    dcc.Store(id="live-odds-store"),
    ui.card(
        html.Div(id="live-odds-status", className="turn", **{"aria-live": "polite"}),
        html.Div(id="live-status", className="state"),
        html.Div(className="filters", style={"marginTop": "18px"}, children=[
            ui.field("Your team", dcc.Dropdown(
                id="live-team", options=TEAM_OPTIONS, value=MY_TEAM, placeholder="Pick your team",
                persistence=True, persistence_type="local"), "grow"),
            ui.position_chips("live-position", POSITIONS),
            ui.check("live-hide-drafted", "Hide drafted players", "hide", on=True),
        ]),
    ),
    html.Div(className="live", children=[
        ui.card(
            ui.table("live-player-table", LIVE_PLAYER_COLUMNS, links=True, filter_action="native", page_size=25,
                     sort_by=[{"column_id": "avg_adp", "direction": "asc"}],
                     conditional=[
                         *[{"if": {"column_id": c, "filter_query": f"{{{c}}} {cut}"}, "color": color, "fontWeight": "600"}
                           for c in ("lasts_next", "lasts_after")
                           for cut, color in (("< 0.35", "var(--low)"), (">= 0.75", "var(--up)"))],
                         {"if": {"filter_query": "{is_drafted} = 1"}, "textDecoration": "line-through", "color": "var(--soft)"},
                     ]),
            title="Players",
            note="During the draft, the Lasts columns show the chance a player is still there at your next turns. "
                 "Orange is unlikely, green is likely. 5% means 5% or less, 95% means 95% or more.",
        ),
        html.Div(className="side", children=[
            ui.card(
                ui.table("live-recent-table", [
                    {"name": "Pick", "id": "pick_no", "type": "numeric"},
                    {"name": "Player", "id": "full_name"},
                    {"name": "Pos", "id": "position"},
                    {"name": "Team", "id": "team"},
                ], sort=False, page_size=10),
                title="Latest picks",
            ),
            ui.card(
                ui.table("live-tier-table", [
                    {"name": "Pos", "id": "position"},
                    {"name": "Tier", "id": "position_tier", "type": "numeric"},
                    {"name": "PPG", "id": "ppg_range"},
                    {"name": "Left", "id": "availability"},
                ], page_size=250, max_height="420px"),
                title="Left in each tier",
                note="Players still available, out of the tier's total. Follows the position filter.",
            ),
        ]),
    ]),
])


@app.callback(
    [Output("live-interval", "disabled"),
     Output("draft-status-interval", "disabled"),
     Output("draft-meta-store", "data")],
    Input("draft-status-interval", "n_intervals"),
)
def check_draft_status(n_intervals):
    """Runs every 60s (including days before the draft -- a single small
    object, cheap to poll that often). This is what turns live-interval's
    5s picks-polling on and off, and what fires the one-time draft-day data
    refresh the moment the draft actually goes live."""
    meta = fetch_draft_meta(DRAFT_ID)
    if meta is None:
        raise dash.exceptions.PreventUpdate

    status = meta.get("status")
    # Sleeper's draft `status` field can lag reality -- confirmed directly
    # against a live draft where 10 real picks already existed while status
    # still read "pre_draft" (an autopick/queue quirk, not a fluke -- it
    # held that way across multiple 60s checks). Don't trust status alone
    # while it says pre_draft; also check whether picks actually exist.
    if status == "pre_draft":
        picks = fetch_draft_picks(DRAFT_ID)
        if picks:
            status = "drafting"
            meta = {**meta, "status": status}

    if status in ("drafting", "paused"):
        if not _draft_refresh_state["done"] and not _draft_refresh_state["in_progress"]:
            threading.Thread(target=_run_draft_day_refresh, daemon=True).start()
        return False, False, meta  # picks-interval on; keep checking status too (watch for "complete")
    elif status == "complete":
        return True, True, meta  # draft's over -- stop both intervals for good
    else:  # pre_draft, or an unrecognized status -- don't poll picks yet
        return True, False, meta


@app.callback(Output("live-picks-store", "data"), Input("live-interval", "n_intervals"))
def poll_draft_picks(n_intervals):
    picks = fetch_draft_picks(DRAFT_ID)
    if picks is None:
        # transient network failure -- keep whatever's already in the Store
        # rather than blowing away the last-known-good picks list.
        raise dash.exceptions.PreventUpdate
    return picks


@app.callback(
    [Output("live-odds-store", "data"), Output("live-odds-status", "children")],
    [Input("live-picks-store", "data"), Input("live-team", "value"), Input("draft-meta-store", "data")],
    State("live-odds-store", "data"),
)
def update_draft_odds(picks, team, draft_meta, shown):
    """Chance each player lasts to `team`'s next two turns, keyed like
    draft_odds.player_key. Runs on every 5s tick, so it stops early when
    neither the picks nor the team changed. Never raises: a failure here
    must not take the rest of the tab down mid-draft."""
    picks = picks or []
    if (draft_meta or {}).get("status") not in ("drafting", "paused"):
        return None, ""
    if not team:
        return None, "Pick your team to see who is likely to last until your next turn."
    # the ids, not just the count: a commissioner can undo and redo a pick
    signature = [team, *(str(p.get("player_id")) for p in picks)]
    if shown and shown.get("signature") == signature:
        raise dash.exceptions.PreventUpdate
    try:
        board, turns = _league_draft().update(picks, team)
    except draft_odds.NotReady as e:
        return None, f"No draft odds: {e}"
    except Exception as e:
        print(f"[draft odds] failed: {e!r}")
        return None, "Draft odds are unavailable right now. Trying again."
    if not turns:
        return {"signature": signature, "turns": [], "chances": {}}, "You have no picks left."
    overall = {p["pick_no"] for p in picks}
    on_clock = all(n in overall for n in range(1, turns[0]))
    chances = {}
    for col, key in (("next", "lasts_next"), ("after", "lasts_after")):
        if col in board and not (col == "next" and on_clock):
            # the backtest does not support anything surer than 5% or 95%
            chances[key] = dict(zip(board["key"], board[col].clip(0.05, 0.95).round(2)))
    if on_clock:
        status = f"You're on the clock at pick {turns[0]}."
        status += f" Your next turn is pick {turns[1]}." if len(turns) > 1 else " This is your last turn."
    else:
        status = f"Your next turn is pick {turns[0]}" + (f", then pick {turns[1]}." if len(turns) > 1 else ".")
    return {"signature": signature, "turns": turns, "chances": chances}, status


@app.callback(
    [Output("live-tier-table", "data"),
     Output("live-player-table", "data"),
     Output("live-player-table", "columns"),
     Output("live-recent-table", "data"),
     Output("live-status", "children")],
    [Input("live-picks-store", "data"), Input("live-hide-drafted", "value"), Input("draft-meta-store", "data"),
     Input("live-odds-store", "data"), Input("live-position", "value")],
)
def update_live_draft(picks, hide_drafted, draft_meta, odds, position=ui.ALL):
    shown = ui.positions_for(position, POSITIONS)
    picks = picks or []
    drafted_ids = {str(p["player_id"]) for p in picks if p.get("player_id")}

    is_drafted_mask = draft_board["player_id"].astype(str).isin(drafted_ids)
    avail_counts = (
        draft_board.assign(is_drafted=is_drafted_mask)
        .groupby(["position", "position_tier"], as_index=False)
        .agg(available=("is_drafted", lambda s: int((~s).sum())))
    )
    tier_df = TIER_SUMMARY.merge(avail_counts, on=["position", "position_tier"], how="left")
    tier_df["available"] = tier_df["available"].fillna(tier_df["tier_total"]).astype(int)
    tier_df["ppg_range"] = tier_df["tier_min_ppg"].round(1).astype(str) + " to " + tier_df["tier_max_ppg"].round(1).astype(str)
    tier_df["availability"] = tier_df["available"].astype(str) + " of " + tier_df["tier_total"].astype(str)
    tier_df = tier_df[tier_df["position"].isin(shown)]
    tier_df = tier_df.sort_values("position", key=lambda s: s.map(POSITIONS.index), kind="stable")
    tier_data = tier_df[["position", "position_tier", "ppg_range", "availability"]].to_dict("records")

    pdf = draft_board.copy()
    pdf["is_drafted"] = is_drafted_mask.astype(int)
    pdf["position_rank_display"] = pdf["position"] + pdf["position_rank"].astype(int).astype(str)
    odds = odds or {}
    columns = list(LIVE_PLAYER_COLUMNS)
    keys = [draft_odds.player_key(n, p, tm) for n, p, tm in zip(pdf["full_name"], pdf["position"], pdf["team"])]
    for i, col in enumerate(("lasts_next", "lasts_after")):
        chance = (odds.get("chances") or {}).get(col)
        if chance:
            # blank for drafted players and for anyone outside the ADP list
            pdf[col] = [None if gone else chance.get(k) for k, gone in zip(keys, is_drafted_mask)]
            # next to ADP, so they are on screen on a phone too
            columns.insert(4 + len(columns) - len(LIVE_PLAYER_COLUMNS), {"name": f"Lasts to #{odds['turns'][i]}", "id": col, "type": "numeric",
                            "format": {"specifier": ".0%"}})
    pdf = pdf[pdf["position"].isin(shown)]
    if "hide" in (hide_drafted or []):
        pdf = pdf[pdf["is_drafted"] == 0]
    pdf = pdf.sort_values(["avg_adp", "position_rank"], na_position="last")
    player_data = pdf.to_dict("records")

    name_lookup = draft_board.set_index(draft_board["player_id"].astype(str))[["full_name", "position", "team"]].to_dict("index")
    recent_rows = []
    for p in ui.picks_so_far(picks)[:10]:
        pid = str(p.get("player_id"))
        info = name_lookup.get(pid)
        meta = p.get("metadata") or {}
        recent_rows.append({
            "pick_no": p.get("pick_no"),
            "round": p.get("round"),
            "full_name": info["full_name"] if info else f"{meta.get('first_name', '')} {meta.get('last_name', '')}".strip(),
            "position": info["position"] if info else meta.get("position"),
            "team": info["team"] if info else meta.get("team"),
        })

    draft_meta = draft_meta or {}
    meta_status = draft_meta.get("status")
    if not DRAFT_ID:
        status = "No draft found for this league and season."
    elif meta_status == "pre_draft":
        status = f"The draft has not started. It is scheduled for {_format_start_time(draft_meta.get('start_time'))}."
    elif _draft_refresh_state["in_progress"]:
        status = "The draft is live. Updating injuries, ADP and projections, which takes a minute or two."
    elif meta_status == "complete":
        status = f"The draft is over. {len(picks)} picks were made." if picks else "The draft is over."
    else:
        status = f"{len(ui.picks_so_far(picks))} picks made. Updates every 5 seconds."
    return tier_data, player_data, columns, recent_rows, status


@app.callback(
    [Output("tabs", "value", allow_duplicate=True),
     Output("dd-player-dropdown", "value", allow_duplicate=True),
     Output("dd-season-dropdown", "value", allow_duplicate=True)],
    Input("live-player-table", "active_cell"),
    [State("live-player-table", "derived_virtual_data"), State("live-player-table", "data")],
    prevent_initial_call=True,
)
def navigate_to_drilldown_from_live_draft(active_cell, virtual_data, raw_data):
    if not active_cell or active_cell["column_id"] != "full_name":
        raise dash.exceptions.PreventUpdate
    rows = virtual_data if virtual_data is not None else raw_data
    player_name = rows[active_cell["row"]]["full_name"]
    return _navigate_to_player(player_name)


# ------------------------------------------------------------------ Hover card
@app.server.route("/player-card")
def player_card():
    """The card assets/hover.js shows for a hovered name. Without a season, the last one he played."""
    name = flask.request.args.get("name", "")
    rows = player_week[player_week["full_name"] == name].sort_values(["season", "week"])
    if rows.empty:
        return "", 404
    latest = rows.iloc[-1]
    seasons = SEASON_STATS[SEASON_STATS["player_id"] == latest["player_id"]]
    season = flask.request.args.get("season", type=int)
    if season is None:
        season = int(seasons["season"].max()) if len(seasons) else CURRENT_SEASON
    weeks = rows[(rows["season"] == season) & (rows["player_id"] == latest["player_id"])]
    team = latest["team"] if pd.notna(latest["team"]) else ""
    if len(seasons) and seasons["season"].iloc[-1] == CURRENT_SEASON:
        # his latest game is fresher than the player list, which misses trades since it was last loaded
        team = seasons["team"].iloc[-1].split("/")[-1]
    return ui.player_card(name, latest["position"], team, season, weeks, seasons)


# --------------------------------------------------------------------- Layout
TABS = [
    ("Board", "draft-board", draft_board_tab), ("Tiers", "draft-tiers", draft_tiers_tab),
    ("Player", "drilldown", drilldown_tab), ("Compare", "compare", compare_tab),
    ("Season stats", "season-stats", season_stats_tab),
    ("Live draft", "live-draft", live_draft_tab),
]
app.layout = html.Main(className="wrap", children=[
    html.H1("Draft helper"),
    dcc.Store(id="scrolled"),
    # mobile_breakpoint=0 keeps the tabs in one scrolling row on a phone instead of stacking them
    dcc.Tabs(id="tabs", value="draft-board", mobile_breakpoint=0, children=[
        dcc.Tab(label=label, value=value, className="tab", selected_className="on", children=content)
        for label, value, content in TABS
    ]),
])

# A name clicked far down a table opens the Player tab, which should start at its top
app.clientside_callback(
    "function(){window.scrollTo(0,0);return window.dash_clientside.no_update}",
    Output("scrolled", "data"), Input("tabs", "value"), prevent_initial_call=True,
)

if __name__ == "__main__":
    # threaded=True so the background draft-day-refresh thread's subprocess
    # calls (which can take 30-60s) don't block the Interval polling
    # requests other tabs/users are making concurrently.
    app.run(debug=False, port=8051, threaded=True)
