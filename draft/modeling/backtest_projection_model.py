"""Offline backtest: does a ridge regression on engineered features beat
(a) Sleeper's own weekly projection and (b) a naive trailing-points
average, at predicting a player's actual fantasy points for a given week?

No dashboard/dbt changes here -- this is purely "is a model worth building
at all," per the walk-forward methodology discussed with the user: train on
seasons strictly before the test season, predict the test season, repeat
per season 2020-2025. A model that doesn't clearly beat both baselines
isn't worth productionizing.

v1 (3 features: trailing points, trailing snap share, opponent SOS) tied
Sleeper's own MAE (5.447 vs 5.450) after tuning an ensemble blend weight --
not a clear win. This version adds 4 more features the fantasy-analytics
community has real evidence for, to see if they close the gap:
  - trailing_red_zone_opportunities: rush_rz_att + rec_rz_tgt, trailing 4
    games. TDs are lumpy/high-variance; red-zone touches predict them
    better than yardage does.
  - trailing_target_share: player's rec_tgt / team's total rec_tgt that
    week (computed using the player's REAL per-week team from
    stg_weekly_matchups, not dim_player's current-team snapshot, which
    would be wrong for anyone ever traded), trailing 4 games. Isolates
    role from touchdown/efficiency variance -- one of the more reliable
    WR/TE predictors.
  - trailing_air_yards: rec_air_yd + pass_air_yd, trailing 4 games. Depth
    of target/throw signals boundary/deep-threat role vs. checkdown, which
    matters for point ceiling.
  - age: season minus birth year (from a fresh, one-off Sleeper players
    pull -- birth_date isn't in our ingested raw_players table). Aging
    curves are well-documented (RBs decline earlier, ~27-28; WRs peak
    later) -- a real signal for a projection, not just recent-form noise.

The 3 new trailing windows (red zone/target share/air yards) reuse the
already-validated 4-game snap-share window rather than being independently
re-optimized per feature -- a reasonable starting assumption (all 3 are
"role" stats like snap share, not point-outcome stats like
trailing_points_avg, which needed a longer 6-game window), not a re-derived
finding the way POINTS_WINDOW/SNAP_WINDOW/SOS_SEASON_WINDOW were.

    python modeling/backtest_projection_model.py
"""

import os

import numpy as np
import pandas as pd
import requests
from dotenv import load_dotenv
from google.cloud import bigquery
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error

load_dotenv()

POINTS_WINDOW = 6
SNAP_WINDOW = 4
SOS_SEASON_WINDOW = 3
ROLE_STAT_WINDOW = 4  # red zone opportunities, target share, air yards -- reused from SNAP_WINDOW, see module docstring
POSITIONS = ["QB", "RB", "WR", "TE"]
TEST_SEASONS = range(2020, 2026)  # needs prior seasons for trailing features
BASE_FEATURES = ["trailing_points_avg", "trailing_snap_share_avg", "opponent_sos"]
NEW_FEATURES = ["trailing_red_zone_opportunities", "trailing_target_share", "trailing_air_yards", "age"]
FEATURES = BASE_FEATURES + NEW_FEATURES


def load_data():
    bq = bigquery.Client()
    project = os.environ["GOOGLE_CLOUD_PROJECT"]

    weeks = bq.query(f"""
        select player_id, season, week, position, actual_points, projected_points, snap_share, rec_tgt
        from `{project}.ff_marts.fct_player_week`
        where season < 2026 and position in ({", ".join(f"'{p}'" for p in POSITIONS)})
        order by player_id, season, week
    """).to_dataframe()

    # team here is the player's REAL per-week team (from Sleeper's raw
    # stats each week), not dim_player's single current-team snapshot --
    # matters for team_total_targets below, which would be wrong for
    # anyone who's ever been traded if computed off the wrong team.
    matchups = bq.query(f"""
        select player_id, season, week, team, opponent
        from `{project}.ff_marts.stg_weekly_matchups`
    """).to_dataframe()

    defense = bq.query(f"""
        select defense_team, season, position, avg_points_allowed_per_game
        from `{project}.ff_marts.fct_defense_vs_position`
    """).to_dataframe()

    role_stats = bq.query(f"""
        select player_id, season, week, stat_name, stat_value
        from `{project}.ff_marts.stg_weekly_stats`
        where stat_name in ('rush_rz_att', 'rec_rz_tgt', 'rec_air_yd', 'pass_air_yd')
    """).to_dataframe()
    role_stats = role_stats.pivot_table(
        index=["player_id", "season", "week"], columns="stat_name", values="stat_value"
    ).reset_index()

    return weeks, matchups, defense, role_stats


def fetch_ages() -> pd.DataFrame:
    """One-off pull of birth_date, direct from Sleeper's live players API --
    not in our ingested raw_players table (fetch_players.py doesn't capture
    it; adding it there was out of scope for this exploratory backtest)."""
    resp = requests.get("https://api.sleeper.app/v1/players/nfl", timeout=60)
    resp.raise_for_status()
    players = resp.json()
    rows = [
        {"player_id": pid, "birth_year": int(p["birth_date"][:4])}
        for pid, p in players.items()
        if p and p.get("birth_date")
    ]
    return pd.DataFrame(rows)


def add_trailing_features(weeks: pd.DataFrame) -> pd.DataFrame:
    weeks = weeks.sort_values(["player_id", "season", "week"]).copy()
    weeks["trailing_points_avg"] = (
        weeks.groupby("player_id")["actual_points"]
        .transform(lambda s: s.shift(1).rolling(POINTS_WINDOW, min_periods=POINTS_WINDOW).mean())
    )
    weeks["trailing_snap_share_avg"] = (
        weeks.groupby("player_id")["snap_share"]
        .transform(lambda s: s.shift(1).rolling(SNAP_WINDOW, min_periods=SNAP_WINDOW).mean())
    )
    return weeks


def add_opponent_sos(weeks: pd.DataFrame, matchups: pd.DataFrame, defense: pd.DataFrame) -> pd.DataFrame:
    """For each player-week, the opponent's trailing 3-season average
    points allowed to this position, using only seasons strictly before
    the season being predicted (no leakage)."""
    weeks = weeks.merge(matchups, on=["player_id", "season", "week"], how="left")

    sos_rows = []
    for season in sorted(weeks["season"].unique()):
        window = defense[(defense["season"] >= season - SOS_SEASON_WINDOW) & (defense["season"] < season)]
        agg = window.groupby(["defense_team", "position"], as_index=False)["avg_points_allowed_per_game"].mean()
        agg["season"] = season
        sos_rows.append(agg.rename(columns={"avg_points_allowed_per_game": "opponent_sos"}))
    sos = pd.concat(sos_rows, ignore_index=True)

    weeks = weeks.merge(
        sos, left_on=["opponent", "season", "position"], right_on=["defense_team", "season", "position"], how="left"
    )
    return weeks.drop(columns=["defense_team"])


def add_role_features(weeks: pd.DataFrame, role_stats: pd.DataFrame, ages: pd.DataFrame) -> pd.DataFrame:
    weeks = weeks.merge(role_stats, on=["player_id", "season", "week"], how="left")
    for col in ["rush_rz_att", "rec_rz_tgt", "rec_air_yd", "pass_air_yd"]:
        if col not in weeks.columns:
            weeks[col] = np.nan
        weeks[col] = weeks[col].fillna(0)
    weeks["red_zone_opportunities"] = weeks["rush_rz_att"] + weeks["rec_rz_tgt"]
    weeks["air_yards"] = weeks["rec_air_yd"] + weeks["pass_air_yd"]

    # Team's total targets that week (using each player's REAL per-week
    # team, already merged in via `team` from stg_weekly_matchups in
    # add_opponent_sos) -- target_share is this player's share of it.
    team_targets = weeks.groupby(["season", "week", "team"], as_index=False)["rec_tgt"].sum()
    team_targets = team_targets.rename(columns={"rec_tgt": "team_total_targets"})
    weeks = weeks.merge(team_targets, on=["season", "week", "team"], how="left")
    weeks["target_share"] = weeks["rec_tgt"].fillna(0) / weeks["team_total_targets"].replace(0, np.nan)

    weeks = weeks.sort_values(["player_id", "season", "week"])
    weeks["trailing_red_zone_opportunities"] = (
        weeks.groupby("player_id")["red_zone_opportunities"]
        .transform(lambda s: s.shift(1).rolling(ROLE_STAT_WINDOW, min_periods=ROLE_STAT_WINDOW).mean())
    )
    weeks["trailing_target_share"] = (
        weeks.groupby("player_id")["target_share"]
        .transform(lambda s: s.shift(1).rolling(ROLE_STAT_WINDOW, min_periods=ROLE_STAT_WINDOW).mean())
    )
    weeks["trailing_air_yards"] = (
        weeks.groupby("player_id")["air_yards"]
        .transform(lambda s: s.shift(1).rolling(ROLE_STAT_WINDOW, min_periods=ROLE_STAT_WINDOW).mean())
    )

    weeks = weeks.merge(ages, on="player_id", how="left")
    weeks["age"] = weeks["season"] - weeks["birth_year"]
    return weeks


def walk_forward_backtest(df: pd.DataFrame, position: str) -> pd.DataFrame:
    # projected_points required too (not just the model's own features) --
    # otherwise the Sleeper baseline can't be computed on the same rows as
    # the model/naive baselines, which would make the three-way comparison
    # unfair (different row sets, different difficulty).
    pos_df = df[df["position"] == position].dropna(subset=FEATURES + ["actual_points", "projected_points"])
    results = []
    for test_season in TEST_SEASONS:
        train = pos_df[pos_df["season"] < test_season]
        test = pos_df[pos_df["season"] == test_season]
        if len(train) < 100 or test.empty:
            continue

        model = Ridge(alpha=1.0)
        model.fit(train[FEATURES], train["actual_points"])
        model_pred = model.predict(test[FEATURES])
        sleeper_pred = test["projected_points"].to_numpy()

        # Blend weight (w on the model, 1-w on Sleeper) picked ON THE
        # TRAINING SET only, via the same walk-forward split -- picking it
        # on the test set would leak test-season information into the
        # weight choice, silently making the blend look better than it'd
        # actually perform in real use.
        train_model_pred = model.predict(train[FEATURES])
        best_w, best_train_mae = 0.0, mean_absolute_error(train["actual_points"], train["projected_points"])
        for w in np.arange(0.0, 1.01, 0.1):
            blend = w * train_model_pred + (1 - w) * train["projected_points"].to_numpy()
            mae = mean_absolute_error(train["actual_points"], blend)
            if mae < best_train_mae:
                best_w, best_train_mae = w, mae

        blend_tuned = best_w * model_pred + (1 - best_w) * sleeper_pred

        results.append({
            "position": position,
            "season": test_season,
            "n_test": len(test),
            "model_mae": mean_absolute_error(test["actual_points"], model_pred),
            "model_corr": np.corrcoef(model_pred, test["actual_points"])[0, 1],
            "sleeper_mae": mean_absolute_error(test["actual_points"], test["projected_points"]),
            "sleeper_corr": test["projected_points"].corr(test["actual_points"]),
            "naive_mae": mean_absolute_error(test["actual_points"], test["trailing_points_avg"]),
            "naive_corr": test["trailing_points_avg"].corr(test["actual_points"]),
            "blend_tuned_w": best_w,
            "blend_tuned_mae": mean_absolute_error(test["actual_points"], blend_tuned),
            "blend_tuned_corr": np.corrcoef(blend_tuned, test["actual_points"])[0, 1],
        })
    return pd.DataFrame(results)


def main():
    print("Loading data from BigQuery...")
    weeks, matchups, defense, role_stats = load_data()
    print("Fetching player ages from Sleeper...")
    ages = fetch_ages()

    weeks = add_trailing_features(weeks)
    weeks = add_opponent_sos(weeks, matchups, defense)
    weeks = add_role_features(weeks, role_stats, ages)

    all_results = []
    for position in POSITIONS:
        res = walk_forward_backtest(weeks, position)
        all_results.append(res)
        print(f"\n=== {position} ===")
        print(res[["season", "n_test", "sleeper_mae", "model_mae", "naive_mae",
                    "blend_tuned_w", "blend_tuned_mae"]].round(3).to_string(index=False))

    combined = pd.concat(all_results, ignore_index=True)
    print("\n=== Overall (weighted by n_test, across all positions/seasons) ===")
    for name in ["sleeper", "model", "naive", "blend_tuned"]:
        weighted_mae = np.average(combined[f"{name}_mae"], weights=combined["n_test"])
        weighted_corr = np.average(combined[f"{name}_corr"], weights=combined["n_test"])
        print(f"{name:>12}:  MAE={weighted_mae:.3f}  corr={weighted_corr:.3f}")
    print(f"\navg tuned blend weight on model (rest on Sleeper): {combined['blend_tuned_w'].mean():.2f}")


if __name__ == "__main__":
    main()
