"""The chance that a player lasts until your next pick in a Sleeper league draft.

Every pick is a choice among the players still available (a conditional logit): ADP sets the order,
and the picking member's open roster spots shift it. Simulating the picks between now and your next
one, many times over, gives each player's chance of still being there.

Fit and tested on the league's own past drafts by `lasts_backtest.py` (decision 0025).
"""

import numpy as np
import pandas as pd
from scipy.optimize import minimize

POS = ["QB", "RB", "WR", "TE", "K", "DEF"]
FLEX = ["RB", "WR", "TE"]
QB, RB, WR, TE, K, DEF = range(6)
RIDGE = 1.0
N_SIMS = 2000
# Spread of what the whole league thinks of a player beyond ADP (news, hype), drawn once per simulated
# draft. Chosen on 2022-2024: without it the model is too sure of itself.
SHOCK = 1.0

ADP_FEATURES = ["log_adp", "log_adp_x_pick", "outside", "outside_x_pick"]
NEED_FEATURES = [
    "is_qb", "is_wr", "is_te", "is_kdef", "kdef_x_left", "second_qb", "second_te", "third_qb_te",
    "open_starter", "depth", "second_kdef", "must_fill",
]  # fmt: skip
HABIT_FEATURES = ["rookies", "n_te", "wr_early", "n_wr"]
FEATURES = ADP_FEATURES + NEED_FEATURES + HABIT_FEATURES


def slots(roster_positions: list[str]) -> tuple[np.ndarray, int]:
    """Dedicated starters per position in POS order, and the number of RB/WR/TE flex spots."""
    need = np.array([roster_positions.count(p) for p in POS])
    return need, sum(s in ("FLEX", "WRRB_FLEX", "REC_FLEX") for s in roster_positions)


def features(
    pool: pd.DataFrame, counts: np.ndarray, pick: int, left: int, early: bool, need, gaps=None
) -> np.ndarray:
    """One row per pool player, plus a last row for "someone outside the ADP list".

    `counts` is the picking member's roster by position before this pick, `left` their picks left
    including this one, `need` the league's `slots`, `gaps` the member's habits from `scout.habits`.
    """
    starters, flex = need
    pos = pool["pos"].to_numpy()
    have = counts[pos]
    qb_te, kdef, rb_wr = np.isin(pos, [QB, TE]), pos >= K, np.isin(pos, [RB, WR])
    open_starter = have < starters[pos]
    unfilled = np.maximum(starters - counts, 0).sum()
    log_adp, log_pick = np.log(pool["adp"].to_numpy()), np.log(pick)
    g = gaps or {}
    x = np.zeros((len(pool) + 1, len(FEATURES)))
    cols = {
        "log_adp": log_adp,
        "log_adp_x_pick": log_adp * log_pick,
        "is_qb": pos == QB,
        "is_wr": pos == WR,
        "is_te": pos == TE,
        "is_kdef": kdef,
        "kdef_x_left": kdef * left,
        "second_qb": (pos == QB) & (have >= 1),
        "second_te": (pos == TE) & (have >= 1),
        "third_qb_te": qb_te & (have >= 2),
        "open_starter": rb_wr & open_starter,
        "depth": rb_wr * np.maximum(have - starters[pos] - flex / 2, 0),
        "second_kdef": kdef & (have >= 1),
        "must_fill": open_starter & (unfilled >= left),
        "rookies": pool["rookie"].to_numpy() * g.get("rookies", 0.0),
        "n_te": (pos == TE) * g.get("n_te", 0.0),
        "wr_early": (pos == WR) * early * g.get("wr_early", 0.0),
        "n_wr": (pos == WR) * (not early) * g.get("n_wr", 0.0),
    }
    for name, v in cols.items():
        x[:-1, FEATURES.index(name)] = v
    # the outside option sits at the ADP list's end, so its constant is a gap to that player
    x[-1, 0], x[-1, 1] = np.log(200.0), np.log(200.0) * log_pick
    x[-1, 2], x[-1, 3] = 1.0, log_pick
    return x


def fit(choices: list[tuple[np.ndarray, int]], use: list[str], ridge: float = RIDGE) -> np.ndarray:
    """Weights over FEATURES from (available players' features, chosen row) pairs. Unused ones are 0."""
    cols = [FEATURES.index(f) for f in use]
    xs = [x[:, cols] for x, _ in choices]
    scale = np.vstack(xs).std(axis=0)
    scale[scale == 0] = 1.0
    xs = [x / scale for x in xs]

    def loss(b):
        total, grad = ridge * b @ b / 2, ridge * b
        for x, (_, y) in zip(xs, choices, strict=True):
            u = x @ b
            top = u.max()
            e = np.exp(u - top)
            z = e.sum()
            total += top + np.log(z) - u[y]
            grad = grad + (e / z) @ x - x[y]
        return total, grad

    res = minimize(loss, np.zeros(len(cols)), jac=True, method="L-BFGS-B", options={"maxiter": 500})
    out = np.zeros(len(FEATURES))
    out[cols] = res.x / scale
    return out


def chance_to_last(
    pool: pd.DataFrame,
    between: list[dict],
    rosters: dict[str, np.ndarray],
    weights: np.ndarray,
    need,
    gaps: dict[str, dict] | None = None,
    shock: float = SHOCK,
    n_sims: int = N_SIMS,
    seed: int = 0,
) -> np.ndarray:
    """Chance each player in `pool` (all still available) survives the picks in `between`.

    `between` holds one dict per pick: member, pick, left, early. `rosters` maps a member to position
    counts now. A member who picks twice in between has their first simulated pick on the roster.
    """
    rng = np.random.default_rng(seed)
    n = len(pool)
    pos = pool["pos"].to_numpy()
    gone = np.zeros((n_sims, n + 1), dtype=bool)
    shared = np.hstack([rng.normal(scale=shock, size=(n_sims, n)), np.zeros((n_sims, 1))])
    state = {m["member"]: np.tile(rosters[m["member"]], (n_sims, 1)) for m in between}
    sims = np.arange(n_sims)
    for m in between:
        mine = state[m["member"]]
        combos, which = np.unique(mine, axis=0, return_inverse=True)
        g = (gaps or {}).get(m["member"])
        u = np.stack(
            [features(pool, c, m["pick"], m["left"], m["early"], need, g) @ weights for c in combos]
        )[which.ravel()]
        u = np.where(gone, -np.inf, u + shared + rng.gumbel(size=u.shape))
        took = u.argmax(axis=1)
        inside = took < n  # an outside pick leaves the pool as it is
        gone[sims[inside], took[inside]] = True
        mine[sims[inside], pos[took[inside]]] += 1
    return 1 - gone[:, :n].mean(axis=0)
