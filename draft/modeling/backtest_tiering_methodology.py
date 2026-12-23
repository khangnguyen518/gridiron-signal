"""Offline backtest: does fct_draft_board's gap-based tiering (a relative
%-drop threshold on projected_points, tier_gap_relative_threshold=0.03)
actually produce tiers that separate REAL outcomes better than the
industry-standard approach, or just a naive equal-sized-bucket baseline?

Industry-standard reference point (verified via web research, not assumed):
Boris Chen's tier sheets -- which FantasyPros' own "tiers" feature is
explicitly modeled on -- cluster players with a Gaussian Mixture Model
(GMM) on aggregated EXPERT RANK, not raw projected points and not a
gap-threshold walk down a sorted list. We can't backtest the "expert rank
as input" half historically -- the community rankings sheet
(int_community_rankings_matched.sql) is truncate-reloaded on every refresh
with no historical archive (see ARCHITECTURE.md) -- so this isolates just
the ALGORITHM question (gap-threshold vs GMM) by feeding both the same
input (week-1 projected_points, the preseason proxy this project's own
fct_draft_board used before it switched to full-season projection
averaging -- see that model's header comment) so the comparison isn't
confounded by also changing the input data.

Methodology: for each season/position, both methods are given the same
number of tiers (whatever the gap method produces) so the comparison is
about boundary PLACEMENT quality, not tier count. Quality is measured as
eta-squared (between-tier variance / total variance in that season's REAL
points_per_game) -- i.e. how much of the real spread in outcomes is
explained by which tier a player landed in. A naive equal-sized-bucket
split is included as a sanity-check floor.

    python modeling/backtest_tiering_methodology.py
"""

import os

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from google.cloud import bigquery
from sklearn.mixture import GaussianMixture

load_dotenv()

POSITIONS = ["QB", "RB", "WR", "TE"]
SEASONS = range(2018, 2026)
TOP_N = 40  # matches dbt_project.yml's own stated tuning range for tier_gap_relative_threshold
TIER_GAP_RELATIVE_THRESHOLD = 0.03
MIN_GAMES_PLAYED = 4  # same small-sample gate fct_draft_board.sql uses elsewhere


def load_data():
    bq = bigquery.Client()
    project = os.environ["GOOGLE_CLOUD_PROJECT"]

    preseason = bq.query(f"""
        select player_id, season, position, projected_points as preseason_value
        from `{project}.ff_marts.fct_player_week`
        where week = 1 and projected_points is not null
            and position in ({", ".join(f"'{p}'" for p in POSITIONS)})
            and season >= {SEASONS.start} and season < {SEASONS.stop}
    """).to_dataframe()

    outcomes = bq.query(f"""
        select player_id, season, position, points_per_game, games_played
        from `{project}.ff_marts.fct_player_season`
        where season >= {SEASONS.start} and season < {SEASONS.stop}
            and games_played >= {MIN_GAMES_PLAYED}
    """).to_dataframe()

    return preseason, outcomes


def gap_based_tiers(values: np.ndarray, threshold: float = TIER_GAP_RELATIVE_THRESHOLD) -> np.ndarray:
    """values must already be sorted descending. Mirrors fct_draft_board.sql's
    ranked/gap_stats/tiered CTEs exactly: tier 1 starts at rank 1, a new tier
    starts whenever the relative drop from the previous player exceeds
    threshold."""
    tiers = np.zeros(len(values), dtype=int)
    tier = 1
    tiers[0] = tier
    for i in range(1, len(values)):
        relative_gap = abs(values[i] - values[i - 1]) / values[i - 1] if values[i - 1] != 0 else 0
        if relative_gap > threshold:
            tier += 1
        tiers[i] = tier
    return tiers


def gmm_tiers(values: np.ndarray, n_components: int) -> np.ndarray:
    """Boris Chen / FantasyPros' actual approach: Gaussian Mixture Model
    clustering, relabeled 1..n_components in descending-value order so tier
    1 is always the best group (GMM's own cluster labels are arbitrary)."""
    if n_components <= 1 or len(values) <= n_components:
        return np.ones(len(values), dtype=int)
    gmm = GaussianMixture(n_components=n_components, random_state=0, n_init=5)
    raw_labels = gmm.fit_predict(values.reshape(-1, 1))
    cluster_means = {c: values[raw_labels == c].mean() for c in set(raw_labels)}
    rank_order = sorted(cluster_means, key=lambda c: -cluster_means[c])
    relabel = {c: i + 1 for i, c in enumerate(rank_order)}
    return np.array([relabel[c] for c in raw_labels])


def naive_equal_buckets(n: int, n_tiers: int) -> np.ndarray:
    return np.array([min(i // int(np.ceil(n / n_tiers)) + 1, n_tiers) for i in range(n)])


def eta_squared(outcome: np.ndarray, tiers: np.ndarray) -> float:
    """Between-group variance / total variance in `outcome`, grouped by
    `tiers` -- how much of the real spread in outcomes is explained by tier
    assignment. 1.0 = tiers perfectly separate outcomes, 0.0 = no better
    than random grouping."""
    grand_mean = outcome.mean()
    total_ss = ((outcome - grand_mean) ** 2).sum()
    if total_ss == 0:
        return np.nan
    between_ss = 0.0
    for t in set(tiers):
        group = outcome[tiers == t]
        between_ss += len(group) * (group.mean() - grand_mean) ** 2
    return between_ss / total_ss


def main():
    print("Loading data from BigQuery...")
    preseason, outcomes = load_data()

    rows = []
    for season in SEASONS:
        for position in POSITIONS:
            pre = preseason[(preseason["season"] == season) & (preseason["position"] == position)]
            pre = pre.sort_values("preseason_value", ascending=False).head(TOP_N)
            merged = pre.merge(outcomes[["player_id", "season", "points_per_game"]], on=["player_id", "season"], how="inner")
            if len(merged) < 15:
                continue

            values = merged["preseason_value"].to_numpy()
            actual = merged["points_per_game"].to_numpy()

            gap_tier = gap_based_tiers(values)
            n_tiers = gap_tier.max()

            gmm_tier = gmm_tiers(values, n_tiers)
            naive_tier = naive_equal_buckets(len(values), n_tiers)

            rows.append({
                "season": season, "position": position, "n_players": len(merged), "n_tiers": n_tiers,
                "eta2_gap": eta_squared(actual, gap_tier),
                "eta2_gmm": eta_squared(actual, gmm_tier),
                "eta2_naive": eta_squared(actual, naive_tier),
            })

    results = pd.DataFrame(rows)
    print("\n=== Per position (mean eta-squared across seasons; higher = tiers better explain real outcome spread) ===")
    print(results.groupby("position")[["eta2_gap", "eta2_gmm", "eta2_naive"]].mean().round(3).to_string())

    print("\n=== Overall ===")
    print(results[["eta2_gap", "eta2_gmm", "eta2_naive"]].mean().round(3).to_string())

    print("\n=== Full detail ===")
    print(results.round(3).to_string(index=False))

    gap_wins = (results["eta2_gap"] > results["eta2_gmm"]).sum()
    gmm_wins = (results["eta2_gmm"] > results["eta2_gap"]).sum()
    print(f"\ngap-method beats GMM in {gap_wins}/{len(results)} season/position cells; GMM beats gap-method in {gmm_wins}/{len(results)}")


if __name__ == "__main__":
    main()
