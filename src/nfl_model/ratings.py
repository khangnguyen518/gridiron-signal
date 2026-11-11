"""Team ratings from betting lines, for games with no line yet (decision 0020).

Each team gets an offense and a defense rating, fit on the implied points of earlier games:

    implied points (team T vs O) = mu + home x is_home + off_T + def_O

by weighted ridge regression. A game's weight halves every `hl` weeks, with `gap` extra weeks
between seasons, and off and def shrink toward 0 (an average team) with penalty `alpha`. Lines
are the market's view of each game, so ratings fit to them already price injuries and form.
A future game's spread is the difference of the two teams' implied points and its total their sum.

`nflm ratings-backtest` tunes the three settings on 2012-2017 and tests on 2019-2025: from the
end of week N, predict the closing lines of the same season's weeks N+1 to 17, against each
team's average implied points so far this season.
"""

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from itertools import product

import numpy as np
import pandas as pd

from nfl_model import config, data, significance

# Relocated franchises keep one rating
RELOCATED = {"OAK": "LV", "SD": "LAC", "STL": "LA"}
TUNE_SEASONS = range(2012, 2018)
TEST_SEASONS = range(2019, 2026)
ORIGINS = range(3, 16)  # end of week N; predict weeks N+1 to LAST_TARGET
LAST_TARGET = 17
WEEKS_PER_SEASON = 18
GRID = {
    "hl": [0.75, 1, 1.5, 2, 3, 4, 6, 8, 12],
    "gap": [0, 2, 4, 8, 16, 32],
    "alpha": [0.01, 0.03, 0.1, 0.3, 1, 3, 10],
}
MIN_WEIGHT = 1e-3  # games weighted below this are dropped from the fit
HORIZONS = [(1, 1), (2, 2), (3, 3), (4, 4), (5, 6), (7, 9), (10, 14)]


@dataclass(frozen=True)
class RatingParams:
    hl: float = 6.0
    gap: float = 16.0
    alpha: float = 10.0


@dataclass
class Ratings:
    mu: float
    home: float
    off: dict[str, float] = field(default_factory=dict)
    defense: dict[str, float] = field(default_factory=dict)

    def implied(self, team: pd.Series, opponent: pd.Series, is_home: pd.Series) -> np.ndarray:
        """Implied points for `team` against `opponent` (0 rating for a team never seen)."""
        off = team.map(self.off).fillna(0.0).to_numpy(float)
        dfn = opponent.map(self.defense).fillna(0.0).to_numpy(float)
        return self.mu + self.home * is_home.astype(float).to_numpy() + off + dfn


def prepare(tg: pd.DataFrame) -> pd.DataFrame:
    """Team-game rows with a line: one row per team per game, relocated codes merged.
    `known_at` is when the line was known (the stored closing line), else kickoff."""
    cols = ["game_id", "season", "week", "kickoff_utc", "lines_known_at", "team", "opponent", "is_home"]
    rows = tg.loc[tg["implied_points"].notna(), cols + ["spread", "total_line", "implied_points"]].copy()
    rows["team"] = rows["team"].replace(RELOCATED)
    rows["opponent"] = rows["opponent"].replace(RELOCATED)
    rows["is_home"] = rows["is_home"].astype(bool)
    rows["known_at"] = rows["lines_known_at"].fillna(rows["kickoff_utc"])
    return rows.reset_index(drop=True)


def week_index(season: pd.Series | int, week: pd.Series | int, gap: float) -> pd.Series | float:
    """Weeks on one clock, with `gap` extra weeks between seasons."""
    return season * (WEEKS_PER_SEASON + gap) + week


def fit(train: pd.DataFrame, season: int, next_week: int, p: RatingParams) -> Ratings:
    """Ratings from `train` (rows whose lines were known before the origin), weighted by how many
    weeks before `next_week` of `season` each game was."""
    age = week_index(season, next_week, p.gap) - week_index(train["season"], train["week"], p.gap)
    w = 0.5 ** (age.to_numpy(float) / p.hl)
    keep = w >= MIN_WEIGHT
    t, w = train[keep], w[keep]
    teams = sorted(set(t["team"]) | set(t["opponent"]))
    idx = {team: i for i, team in enumerate(teams)}
    n, k = len(t), len(teams)
    x = np.zeros((n, 2 + 2 * k))
    x[:, 0] = 1.0
    x[:, 1] = t["is_home"].to_numpy(float)
    rows = np.arange(n)
    x[rows, 2 + t["team"].map(idx).to_numpy()] = 1.0
    x[rows, 2 + k + t["opponent"].map(idx).to_numpy()] = 1.0
    penalty = np.r_[0.0, 0.0, np.full(2 * k, p.alpha)]
    xw = x * w[:, None]
    beta = np.linalg.solve(xw.T @ x + np.diag(penalty), xw.T @ t["implied_points"].to_numpy(float))
    return Ratings(
        mu=float(beta[0]),
        home=float(beta[1]),
        off=dict(zip(teams, beta[2 : 2 + k].tolist(), strict=True)),
        defense=dict(zip(teams, beta[2 + k :].tolist(), strict=True)),
    )


def predict(r: Ratings, games: pd.DataFrame) -> pd.DataFrame:
    """Spread (this team's side), total and implied points for team-game rows."""
    imp = r.implied(games["team"], games["opponent"], games["is_home"])
    opp = r.implied(games["opponent"], games["team"], ~games["is_home"].astype(bool))
    return pd.DataFrame(
        {"spread": imp - opp, "total_line": imp + opp, "implied_points": imp}, index=games.index
    )


def season_average(current: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """Baseline: each team's average implied points so far this season (league average if none)."""
    avg = current.groupby("team")["implied_points"].mean()
    fallback = current["implied_points"].mean()
    imp = games["team"].map(avg).fillna(fallback).to_numpy(float)
    opp = games["opponent"].map(avg).fillna(fallback).to_numpy(float)
    return pd.DataFrame(
        {"spread": imp - opp, "total_line": imp + opp, "implied_points": imp}, index=games.index
    )


def origins(rows: pd.DataFrame, seasons: range) -> list[dict]:
    """For each season and origin week N: the rows of games through week N whose lines were known
    before week N+1's first kickoff (train),
    this season's part of them (current) and the games of weeks N+1 to LAST_TARGET (target)."""
    out = []
    for season in seasons:
        s = rows[rows["season"] == season]
        for n in ORIGINS:
            nxt = s[s["week"] == n + 1]
            if nxt.empty:
                continue
            before = nxt["kickoff_utc"].min()
            # Games through week N only: week N+1's first game has its closing line stored minutes
            # before kickoff, which would put a target's own line in the fit
            done = (rows["season"] < season) | ((rows["season"] == season) & (rows["week"] <= n))
            train = rows[done & (rows["known_at"] < before)]
            target = s[(s["week"] > n) & (s["week"] <= LAST_TARGET)]
            current = train[train["season"] == season]
            out.append({"season": season, "origin": n, "train": train, "current": current, "target": target})
    return out


def run(folds: list[dict], p: RatingParams) -> pd.DataFrame:
    """Ratings and baseline predictions for every fold's target rows."""
    parts = []
    for f in folds:
        t = f["target"]
        rat = predict(fit(f["train"], f["season"], f["origin"] + 1, p), t)
        base = season_average(f["current"], t)
        league = f["current"]["implied_points"].mean()
        parts.append(
            t[
                ["game_id", "season", "week", "team", "is_home", "spread", "total_line", "implied_points"]
            ].assign(
                origin=f["origin"],
                h=t["week"] - f["origin"],
                **{f"rat_{c}": rat[c] for c in rat},
                **{f"avg_{c}": base[c] for c in base},
                league_implied_points=league,
            )
        )
    return pd.concat(parts, ignore_index=True)


def mae(pred: pd.DataFrame, model: str, target: str) -> float:
    rows = pred if target == "implied_points" else pred[pred["is_home"]]
    return float((rows[f"{model}_{target}"] - rows[target]).abs().mean())


def tune(folds: list[dict]) -> tuple[RatingParams, pd.DataFrame]:
    grid = []
    for hl, gap, alpha in product(GRID["hl"], GRID["gap"], GRID["alpha"]):
        p = RatingParams(hl, gap, alpha)
        grid.append({**asdict(p), "mae_implied": mae(run(folds, p), "rat", "implied_points")})
    grid = pd.DataFrame(grid).sort_values("mae_implied").reset_index(drop=True)
    best = RatingParams(**{k: float(grid.loc[0, k]) for k in GRID})
    for k, values in GRID.items():
        if getattr(best, k) in (min(values), max(values)):
            print(f"Warning: best {k} = {getattr(best, k)} is on the edge of its grid {values}: widen it.")
    return best, grid


def by_horizon(pred: pd.DataFrame) -> pd.DataFrame:
    """MAE of ratings, season average and league average by weeks ahead, with a week-clustered
    bootstrap interval on ratings minus season average for implied points."""
    out = []
    for lo, hi in [*HORIZONS, (1, 14)]:
        part = pred[pred["h"].between(lo, hi)]
        if part.empty:
            continue
        row = {"weeks_ahead": f"{lo}" if lo == hi else f"{lo}-{hi}", "lo": lo, "hi": hi, "rows": len(part)}
        for target in ("implied_points", "spread", "total_line"):
            for model in ("rat", "avg"):
                row[f"{model}_{target}"] = mae(part, model, target)
        row["league_implied_points"] = float(
            (part["league_implied_points"] - part["implied_points"]).abs().mean()
        )
        gap = significance.mae_gap(part, "rat_implied_points", "avg_implied_points", y="implied_points")
        row.update(gap_implied=gap["estimate"], gap_lo=gap["lo"], gap_hi=gap["hi"])
        out.append(row)
    return pd.DataFrame(out)


def use_through(table: pd.DataFrame) -> int:
    """The last horizon (weeks ahead) up to which ratings beat the season average on implied
    points with an interval below 0; 0 if they never do (decision 0020)."""
    last = 0
    for row in table[table["weeks_ahead"] != "1-14"].sort_values("lo").itertuples():
        if row.lo != last + 1 or row.gap_hi >= 0:
            break
        last = row.hi
    return last


def main(refresh: bool = False) -> None:
    rows = prepare(data.load_team_games(refresh))
    print(f"Tuning on {TUNE_SEASONS.start}-{TUNE_SEASONS.stop - 1}...")
    best, grid = tune(origins(rows, TUNE_SEASONS))
    print(f"Best: {best}")
    print(f"Testing on {TEST_SEASONS.start}-{TEST_SEASONS.stop - 1}...")
    pred = run(origins(rows, TEST_SEASONS), best)
    table = by_horizon(pred)
    through = use_through(table)

    out_dir = config.OUTPUT_DIR / "ratings_backtests" / datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    grid.to_csv(out_dir / "tuning_grid.csv", index=False)
    table.to_csv(out_dir / "by_horizon.csv", index=False)
    card = json.loads(config.MODEL_CARD.read_text())
    card["ratings"] = {**asdict(best), "use_through_weeks_ahead": through}
    config.MODEL_CARD.write_text(json.dumps(card, indent=2) + "\n")

    pd.set_option("display.width", 200)
    print("\n=== Tuning grid, best 8 (2012-2017, MAE of implied points) ===")
    print(grid.head(8).round(4).to_string(index=False))
    print("\n=== 2019-2025: MAE by weeks ahead (rat = ratings, avg = season average) ===")
    print(table.round(3).to_string(index=False))
    print(f"\nRatings beat the season average through {through} weeks ahead.")
    print(f"Wrote {out_dir}; model/model_card.json now has 'ratings' (commit it to deploy)")
