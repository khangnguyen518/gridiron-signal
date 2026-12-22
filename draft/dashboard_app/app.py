import datetime
import os
import subprocess
import threading

from google.cloud import bigquery
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import dash
from dash import dcc, html, dash_table
from dash.dependencies import Input, Output, State
from dotenv import load_dotenv

from nfl_model import config as nflm_config, draft_odds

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


POSITIONS = sorted(draft_board["position"].dropna().unique().tolist())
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


# ------------------------------------------------------------------- Theme
BG = "#0d1117"
CARD_BG = "#161b22"
CARD_BG_ALT = "#1c2128"
BORDER = "#2a313c"
ACCENT = "#3ee6c4"
ACCENT_DIM = "#1f8f78"
TEXT = "#f2f6fa"
MUTED = "#b7c2cc"
PROJECTED_COLOR = "#f2a65a"

CARD_STYLE = {
    "backgroundColor": CARD_BG, "padding": "20px", "borderRadius": "12px",
    "border": f"1px solid {BORDER}", "boxShadow": "0 4px 14px rgba(0,0,0,0.35)",
}
LABEL_STYLE = {
    "fontWeight": "700", "color": MUTED, "display": "block",
    "marginBottom": "10px", "fontSize": "12px", "textTransform": "uppercase",
    "letterSpacing": "0.05em",
}
TABLE_STYLE_CELL = {
    "padding": "10px", "fontSize": "13px", "fontFamily": "'Inter', 'Segoe UI', sans-serif",
    "backgroundColor": CARD_BG, "color": TEXT, "border": "none",
    "borderBottom": f"1px solid {BORDER}",
}
TABLE_STYLE_HEADER = {
    "fontWeight": "700", "backgroundColor": CARD_BG_ALT, "color": MUTED,
    "border": "none", "borderBottom": f"2px solid {ACCENT}", "textTransform": "uppercase",
    "fontSize": "11px", "letterSpacing": "0.04em",
}
TABLE_STYLE_DATA_CONDITIONAL = [
    {"if": {"row_index": "odd"}, "backgroundColor": CARD_BG_ALT},
    {"if": {"state": "active"}, "backgroundColor": "#22303a", "border": f"1px solid {ACCENT}"},
]
TABLE_STYLE_FILTER = {
    "backgroundColor": CARD_BG_ALT, "border": f"1px solid {BORDER}",
}
TAB_STYLE = {
    "backgroundColor": BG, "color": MUTED, "border": "none", "padding": "14px 22px",
    "fontWeight": "600", "fontSize": "14px",
}
TAB_SELECTED_STYLE = {
    "backgroundColor": CARD_BG, "color": ACCENT, "border": "none",
    "borderBottom": f"3px solid {ACCENT}", "padding": "14px 22px",
    "fontWeight": "700", "fontSize": "14px",
}

PLOTLY_LAYOUT_DEFAULTS = dict(
    template="plotly_dark",
    paper_bgcolor=CARD_BG, plot_bgcolor=CARD_BG,
    font=dict(color=TEXT, family="'Inter', 'Segoe UI', sans-serif"),
)

app = dash.Dash(__name__)
app.index_string = """<!DOCTYPE html>
<html>
    <head>
        {%metas%}
        <title>Fantasy Football Draft Helper</title>
        {%favicon%}
        {%css%}
        <style>
            body { background-color: """ + BG + """; margin: 0; }
            ::-webkit-scrollbar { width: 10px; height: 10px; }
            ::-webkit-scrollbar-track { background: """ + BG + """; }
            ::-webkit-scrollbar-thumb { background: """ + BORDER + """; border-radius: 6px; }
            /* Dark-theme overrides for dcc.Dropdown. Dash 4.x rewrote this
               component entirely (no more react-select) -- the real classes
               are dash-dropdown-* (confirmed by grepping the installed
               dash/dcc/async-dropdown.js bundle), not the old .Select-*
               names a previous pass of this file targeted, which is why the
               dropdown boxes were rendering with unstyled default white
               backgrounds and near-invisible light text the whole time. */
            /* Dash's dropdown component ships its own font-family (reads
               like a plain system-default sans-serif) that doesn't inherit
               the app's font set on the outer layout div -- explicit
               font-family here makes the dropdown's text match the
               surrounding labels/body copy instead of visibly clashing. */
            .dash-dropdown-trigger, .dash-dropdown-content, .dash-dropdown-search,
            .dash-dropdown-wrapper, .dash-dropdown-grid-container,
            .dash-dropdown-value, .dash-dropdown-value-item, .dash-dropdown-placeholder,
            .dash-dropdown-value-count, .dash-dropdown-option, .dash-dropdown-search input {
                font-family: 'Inter', 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif !important;
            }
            .dash-dropdown-trigger, .dash-dropdown-content, .dash-dropdown-search,
            .dash-dropdown-wrapper, .dash-dropdown-grid-container {
                background-color: """ + CARD_BG_ALT + """ !important;
                border-color: """ + BORDER + """ !important;
                color: """ + TEXT + """ !important;
            }
            /* The search box's actual <input> ignores its parent div's
               background (browser default white wins regardless of
               !important on the wrapper) -- has to be targeted directly,
               plus a bare "input" fallback inside the dropdown content in
               case of an extra unstyled wrapper level. */
            .dash-dropdown-search input, .dash-dropdown-content input,
            .dash-dropdown-value, .dash-dropdown-value-item, .dash-dropdown-placeholder,
            .dash-dropdown-value-count {
                background-color: """ + CARD_BG_ALT + """ !important;
                color: """ + TEXT + """ !important;
            }
            .dash-dropdown-options { background-color: """ + CARD_BG_ALT + """ !important; }
            .dash-dropdown-option { background-color: """ + CARD_BG_ALT + """ !important; color: """ + TEXT + """ !important; }
            .dash-dropdown-option:hover, .dash-dropdown-option[aria-selected="true"] {
                background-color: """ + ACCENT_DIM + """ !important; color: """ + TEXT + """ !important;
            }
            .dash-dropdown-trigger-icon, .dash-dropdown-search-icon, .dash-dropdown-clear {
                color: """ + MUTED + """ !important; fill: """ + MUTED + """ !important;
            }
            /* "Select All" / "Deselect All" (multi=True only) rendered as
               default-blue links against the dark panel -- clashing and
               hard to read; recolor to the accent so they read as actions,
               not broken/unstyled text. */
            .dash-dropdown-actions { background-color: """ + CARD_BG_ALT + """ !important; }
            .dash-dropdown-action-button {
                color: """ + ACCENT + """ !important; background-color: transparent !important;
                cursor: pointer;
            }
            .dash-dropdown-action-button:hover { color: """ + TEXT + """ !important; }

            /* dcc.Checklist's own class name (dash-checklist) was already
               correct in an earlier pass -- verified the underlying
               callback logic for both "Ignore Last Game" toggles was
               computing correctly all along, so this was never the actual
               bug. Kept/tightened anyway for a clearer checked-state
               affordance against the dark background. */
            .dash-checklist label { color: """ + TEXT + """ !important; font-size: 13px; cursor: pointer; }
            .dash-checklist input[type="checkbox"] { accent-color: """ + ACCENT + """; cursor: pointer; }

            /* DataTable's per-column filter row ships with no dark-theme styling
               of its own by default (style_filter only covers the cell wrapper,
               not the underlying <input>), so it rendered as a light input with
               near-invisible text against the rest of the dark table. */
            .dash-filter input, input.dash-filter--case {
                background-color: """ + CARD_BG_ALT + """ !important;
                color: """ + TEXT + """ !important;
                border: 1px solid """ + BORDER + """ !important;
            }
            .dash-filter input::placeholder { color: """ + MUTED + """ !important; opacity: 1 !important; }
        </style>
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
draft_board_tab = html.Div(style={"display": "flex", "flexDirection": "column", "gap": "20px"}, children=[
    html.Div(style={"display": "flex", "gap": "20px"}, children=[
        html.Div(style={**CARD_STYLE, "flex": "1", "maxWidth": "320px"}, children=[
            html.Label("Position:", style=LABEL_STYLE),
            dcc.Dropdown(
                id="db-position-dropdown",
                options=[{"label": p, "value": p} for p in POSITIONS],
                value=POSITIONS, multi=True,
            ),
        ]),
        html.Div(style={**CARD_STYLE, "flex": "1", "display": "flex", "flexDirection": "column", "justifyContent": "center"}, children=[
            html.Label(f"{CURRENT_SEASON - 1} Stats Options:", style=LABEL_STYLE),
            dcc.Checklist(id="db-ignore-last-game", options=[{"label": " Ignore Last Game of Season", "value": "ignore"}], value=[]),
        ]),
    ]),
    html.Div(style=CARD_STYLE, children=[
        html.P("Click a player's name to jump to their drill-down.",
               style={"color": MUTED, "fontSize": "12px", "margin": "0 0 12px 0"}),
        dash_table.DataTable(
            id="db-table",
            columns=[
                # Identity (frozen, see fixed_columns below) -- Pos Rank
                # already embeds position ("WR23"), so a separate Pos
                # column next to it was pure redundancy.
                {"name": "Tier", "id": "position_tier", "type": "numeric"},
                {"name": "Pos Rank", "id": "position_rank_display"},
                {"name": "Player", "id": "full_name"},
                {"name": "Team", "id": "team"},
                # Projection / value -- the primary "should I draft this
                # player" signal, so it leads the scrollable region.
                {"name": "Proj PPG", "id": "projected_points", "type": "numeric", "format": {"specifier": ".2f"}},
                {"name": "VORP", "id": "vorp", "type": "numeric", "format": {"specifier": "+.2f"}},
                # Market consensus -- where ADP/experts have this player,
                # and how much the two disagree (landmine_score).
                {"name": "Avg ADP", "id": "avg_adp", "type": "numeric", "format": {"specifier": ".1f"}},
                {"name": "Avg Rank", "id": "avg_rank", "type": "numeric", "format": {"specifier": ".1f"}},
                {"name": "Landmine", "id": "landmine_score", "type": "numeric", "format": {"specifier": "+.1f"}},
                # Role / opportunity -- context for WHY the projection might
                # under/overstate this player's real value.
                {"name": "Depth Chart Rank", "id": "depth_chart_order", "type": "numeric"},
                {"name": "Trailing Snap %", "id": "trailing_snap_share_avg", "type": "numeric", "format": {"specifier": ".1%"}},
                {"name": "Handcuff For", "id": "handcuff_for"},
                {"name": "O-Line Pass Block", "id": "oline_avg_pass_block", "type": "numeric", "format": {"specifier": ".1f"}},
                {"name": "O-Line Run Block", "id": "oline_avg_run_block", "type": "numeric", "format": {"specifier": ".1f"}},
                # Risk.
                {"name": "Injury", "id": "injury_status"},
                {"name": "Injury Rate", "id": "injury_rate", "type": "numeric", "format": {"specifier": ".0%"}},
                # Schedule.
                {"name": "Bye", "id": "bye_week", "type": "numeric"},
                {"name": "SOS Rank", "id": "season_sos_rank", "type": "numeric"},
                # Prior-season reference -- historical context, least
                # time-critical during an actual draft, so it trails.
                {"name": f"{CURRENT_SEASON - 1} PPG", "id": "last_season_points_per_game", "type": "numeric", "format": {"specifier": ".2f"}},
                {"name": f"{CURRENT_SEASON - 1} Total", "id": "last_season_total_points", "type": "numeric", "format": {"specifier": ".2f"}},
                {"name": f"{CURRENT_SEASON - 1} Std Dev", "id": "last_season_points_stddev", "type": "numeric", "format": {"specifier": ".2f"}},
                {"name": f"{CURRENT_SEASON - 1} Avg Pts vs Proj", "id": "last_season_avg_pts_vs_projected", "type": "numeric", "format": {"specifier": "+.2f"}},
            ],
            sort_action="native", page_size=25,
            sort_by=[{"column_id": "avg_adp", "direction": "asc"}],
            # Pins Tier/Pos Rank/Player/Team (the 4 identity columns) on the
            # left while the remaining stat/ADP columns scroll horizontally,
            # and pins the header row so it stays visible scrolling down
            # through 25 rows/page -- fixed_columns/fixed_rows both require
            # an explicit cell width or frozen headers/columns render
            # collapsed/misaligned.
            fixed_columns={"headers": True, "data": 4},
            fixed_rows={"headers": True},
            style_table={"overflowX": "auto", "minWidth": "100%"},
            style_cell={**TABLE_STYLE_CELL, "minWidth": "90px", "width": "110px", "maxWidth": "220px"},
            style_header=TABLE_STYLE_HEADER,
            style_data_conditional=TABLE_STYLE_DATA_CONDITIONAL + [
                {"if": {"column_id": "full_name"}, "color": ACCENT, "fontWeight": "600",
                 "textDecoration": "underline", "cursor": "pointer"},
            ],
        ),
    ]),
])


@app.callback(
    Output("db-table", "data"),
    [Input("db-position-dropdown", "value"), Input("db-ignore-last-game", "value")],
)
def update_draft_board(positions, ignore_last_game):
    dff = draft_board[draft_board["position"].isin(positions or POSITIONS)].copy()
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
draft_tiers_tab = html.Div(style={"display": "flex", "flexDirection": "column", "gap": "20px"}, children=[
    html.Div(style={**CARD_STYLE, "maxWidth": "320px"}, children=[
        html.Label("Position:", style=LABEL_STYLE),
        dcc.Dropdown(
            id="tiers-position-dropdown",
            options=[{"label": p, "value": p} for p in POSITIONS],
            value=POSITIONS[0] if POSITIONS else None, clearable=False,
        ),
    ]),
    html.Div(style=CARD_STYLE, children=[
        html.P("Click a player's bar to jump to their drill-down.",
               style={"color": MUTED, "fontSize": "12px", "margin": "0 0 12px 0"}),
        dcc.Graph(id="tiers-graph"),
    ]),
])


@app.callback(Output("tiers-graph", "figure"), Input("tiers-position-dropdown", "value"))
def update_tiers(position):
    dff = draft_board[draft_board["position"] == position].sort_values("position_rank").head(40)
    dff = dff.iloc[::-1]  # top player at top of the horizontal bar
    fig = px.bar(
        dff, x="projected_points", y="full_name", orientation="h",
        color=dff["position_tier"].astype(str),
        title=f"{position} Draft Tiers (by projected points, gap-based tier breaks)",
        labels={"projected_points": "Projected Points", "full_name": "", "color": "Tier"},
        color_discrete_sequence=px.colors.sequential.Teal_r,
    )
    fig.update_layout(**PLOTLY_LAYOUT_DEFAULTS, margin=dict(t=60, b=40, l=120, r=40), height=900, legend_title_text="Tier")
    return fig


# ---------------------------------------------------------- Player Drill-Down
drilldown_tab = html.Div(style={"display": "flex", "flexDirection": "column", "gap": "20px"}, children=[
    html.Div(style={"display": "flex", "gap": "20px"}, children=[
        html.Div(style={**CARD_STYLE, "flex": "1"}, children=[
            html.Label("Player:", style=LABEL_STYLE),
            dcc.Dropdown(id="dd-player-dropdown", options=[{"label": p, "value": p} for p in PLAYER_OPTIONS],
                         value=PLAYER_OPTIONS[0] if PLAYER_OPTIONS else None, clearable=False),
            html.Div(id="dd-player-info", style={"marginTop": "10px", "color": MUTED, "fontSize": "13px"}),
        ]),
        html.Div(style={**CARD_STYLE, "flex": "1"}, children=[
            html.Label("Season:", style=LABEL_STYLE),
            dcc.Dropdown(id="dd-season-dropdown", options=[{"label": s, "value": s} for s in SEASONS],
                         # Hardcoded to 2025 (not derived from PAST_SEASONS[-1]) --
                         # the last full completed season, so the chart opens
                         # with a real "Actual" line by default instead of
                         # 2026 (no games played yet).
                         value=2025 if 2025 in SEASONS else (SEASONS[-1] if SEASONS else None),
                         clearable=False),
        ]),
        html.Div(style={**CARD_STYLE, "flex": "1", "display": "flex", "flexDirection": "column", "justifyContent": "center"}, children=[
            html.Label("Season-Trend Options:", style=LABEL_STYLE),
            dcc.Checklist(id="dd-ignore-last-game", options=[{"label": " Ignore Last Game of Season", "value": "ignore"}], value=[]),
        ]),
    ]),
    html.Div(style=CARD_STYLE, children=[dcc.Graph(id="dd-graph")]),
    html.Div(style=CARD_STYLE, children=[
        dash_table.DataTable(
            id="dd-table",
            columns=[
                {"name": c, "id": c, "type": "numeric" if c not in ("week",) else "numeric"} for c in [
                    "week", "actual_points", "projected_points", "rush_att", "rush_yd", "rush_td",
                    "rec_tgt", "receptions", "rec_yd", "rec_td", "pass_att", "pass_yd", "pass_td",
                    "snap_share",
                ]
            ],
            sort_action="native", page_size=20,
            style_cell=TABLE_STYLE_CELL, style_header=TABLE_STYLE_HEADER,
            style_data_conditional=TABLE_STYLE_DATA_CONDITIONAL,
        ),
    ]),
    html.Div(style=CARD_STYLE, children=[
        html.P("Season-by-season stats for this player, most recent first.",
               style={"color": MUTED, "fontSize": "12px", "margin": "0 0 12px 0"}),
        dash_table.DataTable(
            id="dd-season-stats-table",
            columns=[
                {"name": c, "id": c} for c in [
                    "season", "team", "games_played", "total_actual_points",
                    "points_per_game", "points_stddev", "positional_rank",
                ]
            ],
            sort_action="native", page_size=10,
            style_cell=TABLE_STYLE_CELL, style_header=TABLE_STYLE_HEADER,
            style_data_conditional=TABLE_STYLE_DATA_CONDITIONAL,
        ),
    ]),
    html.Div(style={"display": "flex", "gap": "20px"}, children=[
        html.Div(style={**CARD_STYLE, "flex": "1"}, children=[dcc.Graph(id="dd-ppg-by-season-graph")]),
        html.Div(style={**CARD_STYLE, "flex": "1"}, children=[dcc.Graph(id="dd-total-by-season-graph")]),
    ]),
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
    fig.add_trace(go.Scatter(x=dff["week"], y=dff["actual_points"], mode="lines+markers", name="Actual", line=dict(color=ACCENT)))
    fig.add_trace(go.Scatter(x=dff["week"], y=dff["projected_points"], mode="lines+markers", name="Projected", line=dict(color=PROJECTED_COLOR)))
    fig.update_layout(
        **PLOTLY_LAYOUT_DEFAULTS,
        title=f"{player_name} -- Actual vs Projected Points ({season})",
        xaxis_title="Week", yaxis_title="Points",
        hovermode="x unified", margin=dict(t=60, b=40, l=40, r=40),
    )
    return fig, round2(dff).to_dict("records")


@app.callback(Output("dd-player-info", "children"), Input("dd-player-dropdown", "value"))
def update_player_info(player_name):
    rows = player_week[player_week["full_name"] == player_name]
    if rows.empty:
        return ""
    latest = rows.sort_values(["season", "week"]).iloc[-1]
    return f"Team: {latest['team']}  |  Position: {latest['position']}"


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
        "points_per_game", "points_stddev", "positional_rank",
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

    ppg_fig = px.bar(
        stats, x="season", y="points_per_game",
        title=f"{player_name} -- Points Per Game by Season (last {len(PAST_SEASONS)})",
        labels={"season": "Season", "points_per_game": "Points / Game"},
        color_discrete_sequence=[ACCENT],
    )
    ppg_fig.update_layout(**PLOTLY_LAYOUT_DEFAULTS, margin=dict(t=60, b=40, l=40, r=40), xaxis=dict(type="category"))

    total_fig = px.bar(
        stats, x="season", y="total_actual_points",
        title=f"{player_name} -- Total Points by Season (last {len(PAST_SEASONS)})",
        labels={"season": "Season", "total_actual_points": "Total Points"},
        color_discrete_sequence=[PROJECTED_COLOR],
    )
    total_fig.update_layout(**PLOTLY_LAYOUT_DEFAULTS, margin=dict(t=60, b=40, l=40, r=40), xaxis=dict(type="category"))
    return ppg_fig, total_fig


# --------------------------------------------------------------- Season Stats
season_stats_tab = html.Div(style={"display": "flex", "flexDirection": "column", "gap": "20px"}, children=[
    html.Div(style={"display": "flex", "gap": "20px"}, children=[
        html.Div(style={**CARD_STYLE, "flex": "1"}, children=[
            html.Label("Season:", style=LABEL_STYLE),
            dcc.Dropdown(id="ss-season-dropdown", options=[{"label": s, "value": s} for s in SEASONS],
                         value=SEASONS[-2] if len(SEASONS) > 1 else (SEASONS[0] if SEASONS else None), clearable=False),
        ]),
        html.Div(style={**CARD_STYLE, "flex": "1"}, children=[
            html.Label("Position:", style=LABEL_STYLE),
            dcc.Dropdown(
                id="ss-position-dropdown",
                options=[{"label": p, "value": p} for p in POSITIONS],
                value=POSITIONS, multi=True,
            ),
        ]),
        html.Div(style={**CARD_STYLE, "flex": "1", "display": "flex", "flexDirection": "column", "justifyContent": "center"}, children=[
            html.Label("Options:", style=LABEL_STYLE),
            dcc.Checklist(id="ss-ignore-last-game", options=[{"label": " Ignore Last Game of Season", "value": "ignore"}], value=[]),
        ]),
    ]),
    html.Div(style=CARD_STYLE, children=[dcc.Graph(id="ss-scatter")]),
    html.Div(style=CARD_STYLE, children=[
        html.P("Click a player's name to jump to their drill-down.",
               style={"color": MUTED, "fontSize": "12px", "margin": "0 0 12px 0"}),
        dash_table.DataTable(
            id="ss-table",
            columns=[
                {"name": c, "id": c, "type": "numeric" if c not in ("full_name", "position", "team") else "text"} for c in [
                    "positional_rank", "full_name", "position", "team", "games_played",
                    "total_actual_points", "points_per_game", "points_stddev",
                ]
            ],
            sort_action="native", page_size=25,
            style_cell=TABLE_STYLE_CELL, style_header=TABLE_STYLE_HEADER,
            style_data_conditional=TABLE_STYLE_DATA_CONDITIONAL + [
                {"if": {"column_id": "full_name"}, "color": ACCENT, "fontWeight": "600",
                 "textDecoration": "underline", "cursor": "pointer"},
            ],
        ),
    ]),
])


@app.callback(
    [Output("ss-scatter", "figure"), Output("ss-table", "data")],
    [Input("ss-season-dropdown", "value"), Input("ss-position-dropdown", "value"), Input("ss-ignore-last-game", "value")],
)
def update_season_stats(season, positions, ignore_last_game):
    exclude_last_game = "ignore" in (ignore_last_game or [])
    pw = player_week[player_week["season"] == season]
    dff = compute_season_stats(pw, exclude_last_game=exclude_last_game)
    dff = dff[dff["position"].isin(positions or POSITIONS)]
    dff = dff.dropna(subset=["total_actual_points"])

    fig = px.scatter(
        dff, x="total_projected_points", y="total_actual_points", color="position",
        hover_name="full_name", title=f"Projected vs Actual Total Points ({season})",
        labels={"total_projected_points": "Projected", "total_actual_points": "Actual"},
        color_discrete_sequence=px.colors.qualitative.Prism,
    )
    if not dff.empty:
        lo = float(min(dff["total_projected_points"].min(), dff["total_actual_points"].min()))
        hi = float(max(dff["total_projected_points"].max(), dff["total_actual_points"].max()))
        fig.add_trace(go.Scatter(x=[lo, hi], y=[lo, hi], mode="lines", name="y = x (on projection)",
                                  line=dict(dash="dash", color=MUTED)))
    fig.update_layout(**PLOTLY_LAYOUT_DEFAULTS, margin=dict(t=60, b=40, l=40, r=40))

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
    Input("tiers-graph", "clickData"),
    prevent_initial_call=True,
)
def navigate_to_drilldown_from_tiers(click_data):
    if not click_data:
        raise dash.exceptions.PreventUpdate
    player_name = click_data["points"][0]["y"]
    return _navigate_to_player(player_name)


# ------------------------------------------------------------------ Live Draft
LIVE_PLAYER_COLUMNS = [
    {"name": "Tier", "id": "position_tier", "type": "numeric"},
    {"name": "Pos Rank", "id": "position_rank_display"},
    {"name": "Player", "id": "full_name"},
    {"name": "Team", "id": "team"},
    {"name": "Proj PPG", "id": "projected_points", "type": "numeric", "format": {"specifier": ".2f"}},
    {"name": "VORP", "id": "vorp", "type": "numeric", "format": {"specifier": "+.2f"}},
    {"name": "Avg ADP", "id": "avg_adp", "type": "numeric", "format": {"specifier": ".1f"}},
]

live_draft_tab = html.Div(style={"display": "flex", "flexDirection": "column", "gap": "20px"}, children=[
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
    html.Div(style={"display": "flex", "gap": "20px"}, children=[
        html.Div(style={**CARD_STYLE, "flex": "2", "display": "flex", "alignItems": "center"}, children=[
            html.Div([
                html.Div(id="live-status", style={"color": MUTED, "fontSize": "13px"}),
                html.Div(id="live-odds-status", style={"color": TEXT, "fontSize": "15px", "fontWeight": "600", "marginTop": "6px"}),
            ]),
        ]),
        html.Div(style={**CARD_STYLE, "flex": "1"}, children=[
            html.Label("Your team:", htmlFor="live-team", style=LABEL_STYLE),
            dcc.Dropdown(id="live-team", options=TEAM_OPTIONS, value=MY_TEAM, placeholder="Pick your team",
                         persistence=True, persistence_type="local"),
        ]),
        html.Div(style={**CARD_STYLE, "flex": "1", "display": "flex", "flexDirection": "column", "justifyContent": "center"}, children=[
            html.Label("Options:", style=LABEL_STYLE),
            dcc.Checklist(id="live-hide-drafted", options=[{"label": " Hide Drafted Players", "value": "hide"}], value=[]),
        ]),
    ]),
    html.Div(style=CARD_STYLE, children=[
        html.H3("Available Players", style={"margin": "0 0 4px 0", "color": TEXT, "fontSize": "16px"}),
        html.P("Drafted players are struck through (or hidden entirely via the checkbox above). Click a name to jump to their drill-down. "
               "The Lasts columns show the chance a player is still there at your next turns: orange is unlikely, green is likely. "
               "5% means 5% or less, 95% means 95% or more.",
               style={"color": MUTED, "fontSize": "12px", "margin": "0 0 12px 0"}),
        dash_table.DataTable(
            id="live-player-table",
            columns=LIVE_PLAYER_COLUMNS,
            sort_action="native", filter_action="native", page_size=25,
            sort_by=[{"column_id": "avg_adp", "direction": "asc"}],
            style_cell=TABLE_STYLE_CELL, style_header=TABLE_STYLE_HEADER, style_filter=TABLE_STYLE_FILTER,
            style_data_conditional=TABLE_STYLE_DATA_CONDITIONAL + [
                {"if": {"column_id": "full_name"}, "color": ACCENT, "fontWeight": "600",
                 "textDecoration": "underline", "cursor": "pointer"},
                *[{"if": {"column_id": c, "filter_query": f"{{{c}}} {cut}"}, "color": color, "fontWeight": "600"}
                  for c in ("lasts_next", "lasts_after") for cut, color in (("< 0.35", "#f59a62"), (">= 0.75", "#4ccf8c"))],
                {"if": {"filter_query": "{is_drafted} = 1"}, "textDecoration": "line-through", "color": MUTED, "opacity": "0.55"},
            ],
        ),
    ]),
    html.Div(style=CARD_STYLE, children=[
        html.H3("Available by Tier", style={"margin": "0 0 4px 0", "color": TEXT, "fontSize": "16px"}),
        html.P("Available / total players in that tier. Filter the Pos column to focus on one position.",
               style={"color": MUTED, "fontSize": "12px", "margin": "0 0 12px 0"}),
        dash_table.DataTable(
            id="live-tier-table",
            columns=[
                {"name": "Pos", "id": "position"},
                {"name": "Tier", "id": "position_tier", "type": "numeric"},
                {"name": "PPG Range", "id": "ppg_range"},
                {"name": "Available", "id": "availability"},
            ],
            sort_action="native", filter_action="native", page_size=50,
            sort_by=[{"column_id": "position", "direction": "asc"}, {"column_id": "position_tier", "direction": "asc"}],
            style_cell=TABLE_STYLE_CELL, style_header=TABLE_STYLE_HEADER, style_filter=TABLE_STYLE_FILTER,
            style_data_conditional=TABLE_STYLE_DATA_CONDITIONAL,
        ),
    ]),
    html.Div(style=CARD_STYLE, children=[
        html.H3("Recently Drafted", style={"margin": "0 0 12px 0", "color": TEXT, "fontSize": "16px"}),
        dash_table.DataTable(
            id="live-recent-table",
            columns=[
                {"name": "Pick", "id": "pick_no", "type": "numeric"},
                {"name": "Round", "id": "round", "type": "numeric"},
                {"name": "Player", "id": "full_name"},
                {"name": "Pos", "id": "position"},
                {"name": "Team", "id": "team"},
            ],
            sort_action="native", page_size=10,
            style_cell=TABLE_STYLE_CELL, style_header=TABLE_STYLE_HEADER,
            style_data_conditional=TABLE_STYLE_DATA_CONDITIONAL,
        ),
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
     Input("live-odds-store", "data")],
)
def update_live_draft(picks, hide_drafted, draft_meta, odds):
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
    tier_df["ppg_range"] = tier_df["tier_min_ppg"].round(1).astype(str) + "–" + tier_df["tier_max_ppg"].round(1).astype(str)
    tier_df["availability"] = tier_df["available"].astype(str) + "/" + tier_df["tier_total"].astype(str)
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
            columns.append({"name": f"Lasts to #{odds['turns'][i]}", "id": col, "type": "numeric",
                            "format": {"specifier": ".0%"}})
    if "hide" in (hide_drafted or []):
        pdf = pdf[pdf["is_drafted"] == 0]
    pdf = pdf.sort_values(["avg_adp", "position_rank"], na_position="last")
    player_data = pdf.to_dict("records")

    name_lookup = draft_board.set_index(draft_board["player_id"].astype(str))[["full_name", "position", "team"]].to_dict("index")
    recent_rows = []
    for p in sorted(picks, key=lambda p: -(p.get("pick_no") or 0))[:10]:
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
        status = "No draft found for this league/season -- live picks unavailable."
    elif meta_status == "pre_draft":
        status = f"Draft not started yet -- scheduled for {_format_start_time(draft_meta.get('start_time'))}. Checking every 60s."
    elif _draft_refresh_state["in_progress"]:
        status = "Draft is live! Refreshing draft-day data (injuries, ADP, projections) before showing picks..."
    elif meta_status == "complete":
        status = f"Draft complete -- {len(picks)} total picks. No longer polling."
    else:
        status = f"{len(picks)} picks made so far. Polling every 5s."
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


# --------------------------------------------------------------------- Layout
app.layout = html.Div(
    style={"fontFamily": "'Inter', 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif", "backgroundColor": BG,
           "padding": "30px", "minHeight": "100vh", "color": TEXT},
    children=[
        html.Div(style={"background": f"linear-gradient(135deg, {CARD_BG_ALT} 0%, {BG} 100%)",
                         "padding": "24px 30px", "borderRadius": "12px",
                         "border": f"1px solid {BORDER}", "marginBottom": "24px"}, children=[
            html.H1("Fantasy Football Draft Helper", style={"margin": "0 0 8px 0", "color": TEXT,
                                                              "fontSize": "28px", "fontWeight": "700"}),
            html.P(f"Sleeper league scoring applied to real NFL stats/projections, 2018-{CURRENT_SEASON}.",
                   style={"margin": "0", "color": ACCENT, "fontSize": "14px", "fontWeight": "600"}),
        ]),
        dcc.Tabs(id="tabs", value="draft-board", style={"borderBottom": f"1px solid {BORDER}"}, children=[
            dcc.Tab(label="Draft Board", value="draft-board", style=TAB_STYLE, selected_style=TAB_SELECTED_STYLE,
                    children=[html.Div(style={"marginTop": "20px"}, children=[draft_board_tab])]),
            dcc.Tab(label="Draft Tiers", value="draft-tiers", style=TAB_STYLE, selected_style=TAB_SELECTED_STYLE,
                    children=[html.Div(style={"marginTop": "20px"}, children=[draft_tiers_tab])]),
            dcc.Tab(label="Player Drill-Down", value="drilldown", style=TAB_STYLE, selected_style=TAB_SELECTED_STYLE,
                    children=[html.Div(style={"marginTop": "20px"}, children=[drilldown_tab])]),
            dcc.Tab(label="Season Stats", value="season-stats", style=TAB_STYLE, selected_style=TAB_SELECTED_STYLE,
                    children=[html.Div(style={"marginTop": "20px"}, children=[season_stats_tab])]),
            dcc.Tab(label="Live Draft", value="live-draft", style=TAB_STYLE, selected_style=TAB_SELECTED_STYLE,
                    children=[html.Div(style={"marginTop": "20px"}, children=[live_draft_tab])]),
        ]),
    ],
)

if __name__ == "__main__":
    # threaded=True so the background draft-day-refresh thread's subprocess
    # calls (which can take 30-60s) don't block the Interval polling
    # requests other tabs/users are making concurrently.
    app.run(debug=False, port=8051, threaded=True)
