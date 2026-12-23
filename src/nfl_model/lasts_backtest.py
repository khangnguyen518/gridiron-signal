"""Walk-forward test of `lasts.py` on a league's own past drafts.

For every pick with other members' picks before the same member's next one, it predicts which players
last, using only earlier drafts to fit. Seasons through 2024 were used to choose the features and the
settings; 2025 and 2026 are the test.
"""

from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from nfl_model import config, lasts, scout, sleeper

# name -> (features, shared shock). Each one's shock is its best on 2022-2024.
VARIANTS = {
    "adp": (lasts.ADP_FEATURES, 0.0),
    "adp+need": (lasts.ADP_FEATURES + lasts.NEED_FEATURES, lasts.SHOCK),
    "adp+need+habits": (lasts.ADP_FEATURES + lasts.NEED_FEATURES + lasts.HABIT_FEATURES, lasts.SHOCK),
    "adp+need+overdue": (lasts.ADP_FEATURES + lasts.NEED_FEATURES + lasts.OVERDUE, 0.0),
}
LIVE = "adp"  # what `nflm draft-odds` uses: the others did not beat it (decision 0025)
WHOLE_DRAFT = "adp+need+overdue"  # what `nflm draft-sim` uses: best over a whole draft (decision 0026)
TEST_SEASONS = [2025, 2026]


def pool(season: int, current: int) -> pd.DataFrame:
    """The season's ADP list: key, name, pos (index into lasts.POS), nfl_team, adp, rookie."""
    df = pd.DataFrame(scout.adp_rows(season, current))[["name", "position", "team", "adp"]]
    df["position"] = df["position"].replace({"PK": "K"})
    df = df[df["position"].isin(lasts.POS) & (df["adp"] > 0)]
    is_def = df["position"] == "DEF"
    df["key"] = np.where(is_def, df["team"], df["name"].map(scout.norm_name)) + "|" + df["position"]
    exp = {}
    for p in sleeper.players().values():
        if p and p.get("position") in scout.SKILL and p.get("years_exp") is not None:
            name = scout.norm_name(f"{p.get('first_name', '')} {p.get('last_name', '')}")
            exp.setdefault(f"{name}|{p['position']}", set()).add(p["years_exp"])
    now = int(sleeper.state()["season"])
    df["rookie"] = [now - season in exp.get(k, ()) for k in df["key"]]
    df["pos"] = df["position"].map(lasts.POS.index)
    return df.sort_values("adp").drop_duplicates("key").reset_index(drop=True)


def pick_keys(picks: pd.DataFrame) -> pd.Series:
    """The pool key of each drafted player."""
    name = np.where(picks["position"] == "DEF", picks["nfl_team"], picks["player"].map(scout.norm_name))
    return pd.Series(name, index=picks.index) + "|" + picks["position"]


def habit_gaps(picks: pd.DataFrame, season: int) -> dict[str, dict]:
    """member -> habit -> shrunk gap, from drafts before `season` only."""
    before = picks[picks["season"] < season]
    if before["season"].nunique() < 2:
        return {}
    drafts = scout.member_drafts(before)
    out: dict[str, dict] = {}
    for h in lasts.HABIT_FEATURES:
        x = drafts[["user_id", "season"]].assign(value=drafts[h].astype(float))
        for uid, gap in scout.shrink(x, min_drafts=2)["gap"].items():
            out.setdefault(uid, {})[h] = gap
    return out


def states(draft: pd.DataFrame, players: pd.DataFrame, need, gaps: dict) -> list[dict]:
    """The board before each non-keeper pick of one draft, in pick order."""
    d = draft.assign(key=pick_keys(draft)).sort_values("pick")
    row = {k: i for i, k in enumerate(players["key"])}
    kept, live = d[d["keeper"]], d[~d["keeper"]]
    free = np.ones(len(players), dtype=bool)
    free[[row[k] for k in kept["key"] if k in row]] = False
    counts = {u: np.zeros(len(lasts.POS), dtype=int) for u in d["user_id"].unique()}
    for r in kept.itertuples():
        counts[r.user_id][lasts.POS.index(r.position)] += 1
    left = live.groupby("user_id").size().to_dict()
    out = []
    for r in live.itertuples():
        out.append(
            {
                "season": r.season,
                "member": r.user_id,
                "pick": r.pick,
                "round": r.round,
                "left": left[r.user_id],
                "early": r.round <= scout.EARLY_ROUNDS,
                "free": free.copy(),
                "rosters": {u: c.copy() for u, c in counts.items()},
                "took": row.get(r.key),
                "gaps": gaps,
                "players": players,
                "need": need,
            }
        )
        if r.key in row:
            free[row[r.key]] = False
        if r.position in lasts.POS:
            counts[r.user_id][lasts.POS.index(r.position)] += 1
        left[r.user_id] -= 1
    return out


def choices(sts: list[dict]) -> list[tuple[np.ndarray, int]]:
    """Each pick as (features of who was available, the row taken)."""
    out = []
    for s in sts:
        avail = np.flatnonzero(s["free"])
        x = lasts.features(
            s["players"].iloc[avail], s["rosters"][s["member"]], s["pick"], s["left"], s["early"],
            s["need"], s["gaps"].get(s["member"]),
        )  # fmt: skip
        y = len(avail) if s["took"] is None else int(np.searchsorted(avail, s["took"]))
        out.append((x, y))
    return out


def score(sts: list[dict], weights: dict[str, np.ndarray], n_sims: int = lasts.N_SIMS) -> pd.DataFrame:
    """One row per pick, player and model: the predicted chance to last and whether the player did.

    Players are the best available by ADP, twice as many as the picks in between plus five: the ones a
    drafter could wonder about.
    """
    rows = []
    for i, s in enumerate(sts):
        nxt = next((j for j in range(i + 1, len(sts)) if sts[j]["member"] == s["member"]), None)
        if nxt is None or nxt == i + 1:
            continue
        free = s["free"].copy()
        if s["took"] is not None:
            free[s["took"]] = False
        avail = np.flatnonzero(free)
        players, between = s["players"].iloc[avail], sts[i + 1 : nxt]
        near = np.arange(min(len(avail), 2 * len(between) + 5))
        base = {
            "season": s["season"], "pick": s["pick"], "round": s["round"], "gap": len(between),
            "key": players["key"].to_numpy()[near], "position": players["position"].to_numpy()[near],
            "lasted": sts[nxt]["free"][avail][near],
        }  # fmt: skip
        rows.append(pd.DataFrame({**base, "model": "count", "p": (near >= len(between)).astype(float)}))
        for name, w in weights.items():
            shock = VARIANTS[name][1]
            p = lasts.chance_to_last(
                players, between, s["rosters"], w, s["need"], s["gaps"], shock, n_sims, i
            )
            rows.append(pd.DataFrame({**base, "model": name, "p": p[near]}))
    return pd.concat(rows, ignore_index=True)


def summary(scored: pd.DataFrame) -> pd.DataFrame:
    """Brier score, log loss and right calls (chance above or below one half) per season and model."""
    p = scored["p"].clip(0.005, 0.995)
    s = scored.assign(
        brier=(scored["p"] - scored["lasted"]) ** 2,
        log_loss=-np.where(scored["lasted"], np.log(p), np.log(1 - p)),
        right=(scored["p"] >= 0.5) == scored["lasted"],
    )
    cols = ["brier", "log_loss", "right"]
    return pd.concat([s.groupby(["season", "model"])[cols].mean(), pd.concat(
        {"all": s.groupby("model")[cols].mean()}, names=["season"])])  # fmt: skip


def load(league_id: str) -> tuple[pd.DataFrame, dict[int, list[dict]]]:
    """Past picks, and every past draft's states by season."""
    picks, _ = scout.load(league_id)
    need = lasts.slots(sleeper.league(league_id)["roster_positions"])
    current = int(picks["season"].max())
    return picks, {
        int(y): states(d, pool(int(y), current), need, habit_gaps(picks, y))
        for y, d in picks.groupby("season")
    }


def score_season(sts: dict[int, list[dict]], season: int) -> pd.DataFrame:
    """Score one draft with weights fit on every earlier one."""
    train = [c for y, s in sts.items() if y < season for c in choices(s)]
    return score(sts[season], {v: lasts.fit(train, use) for v, (use, _) in VARIANTS.items()})


def score_whole_draft(sts: dict[int, list[dict]], season: int, n_sims: int = 4000) -> pd.DataFrame:
    """Simulate one draft from its first pick: one row per later pick, player and model, with the chance
    the player is still there and whether he was. Players are those whose ADP is near the pick."""
    train = [c for y, s in sts.items() if y < season for c in choices(s)]
    first = sts[season][0]
    at = np.flatnonzero(first["free"])
    players = first["players"].iloc[at].reset_index(drop=True)
    adp, rows = players["adp"].to_numpy(), []
    for name in ("adp", "adp+need", WHOLE_DRAFT):
        use, shock = VARIANTS[name]
        w = lasts.fit(train, use)
        taken = lasts.simulate_draft(players, sts[season], first["rosters"], w, first["need"], shock, n_sims)
        there = lasts.still_there(taken, len(players), np.zeros(len(sts[season]), dtype=bool))
        for i, s in enumerate(sts[season]):
            near = (adp > 0.4 * s["pick"]) & (adp < 2 * s["pick"] + 10)
            rows.append(
                pd.DataFrame(
                    {"season": season, "model": name, "p": there[i, near], "lasted": s["free"][at][near]}
                )
            )
    return pd.concat(rows, ignore_index=True)


def gap_interval(scored: pd.DataFrame, a: str, b: str, n: int = 4000) -> tuple[float, float, float]:
    """Brier of model `a` minus `b` (below zero: `a` is better) and its 95% interval, resampling whole
    rounds: picks in the same round share the same available players."""
    s = scored.assign(sq=(scored["p"] - scored["lasted"]) ** 2)
    w = s.pivot_table(index=["season", "round", "pick", "key"], columns="model", values="sq")
    g = (w[a] - w[b]).groupby(["season", "round"]).agg(["sum", "size"]).to_numpy()
    i = np.random.default_rng(0).integers(len(g), size=(n, len(g)))
    boot = g[i, 0].sum(axis=1) / g[i, 1].sum(axis=1)
    return g[:, 0].sum() / g[:, 1].sum(), *np.quantile(boot, [0.025, 0.975])


def calibration(scored: pd.DataFrame) -> str:
    """Predicted chance against the share who lasted, by band."""
    bins = pd.cut(scored["p"], [-0.01, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0])
    cal = scored.groupby(bins, observed=True).agg(
        players=("p", "size"), predicted=("p", "mean"), lasted=("lasted", "mean")
    )
    return cal.round(3).to_string()


def main(league_id: str) -> None:
    """Run the test seasons, print the scores and calibration, and save every prediction."""
    _, sts = load(league_id)
    seasons = [y for y in TEST_SEASONS if y in sts and any(e < y for e in sts)]
    if not seasons:
        raise SystemExit("This league needs a 2025 or 2026 draft and an earlier one to test on.")
    with ProcessPoolExecutor(len(seasons)) as ex:
        parts = list(
            ex.map(score_season, [{k: s for k, s in sts.items() if k <= y} for y in seasons], seasons)
        )
    scored = pd.concat(parts, ignore_index=True)
    out = config.OUTPUT_DIR / "lasts"
    out.mkdir(parents=True, exist_ok=True)
    scored.to_csv(out / "backtest.csv", index=False)
    print(summary(scored).round(4).to_string())
    for a, b in (("adp+need", "adp"), ("adp+need+habits", "adp+need"), ("adp+need+overdue", "adp")):
        d, lo, hi = gap_interval(scored, a, b)
        print(f"Brier, {a} minus {b}: {d:+.4f} (95% {lo:+.4f} to {hi:+.4f})")
    print(f"\n{LIVE}, next turn, predicted against real:")
    print(calibration(scored[scored["model"] == LIVE]))
    whole = pd.concat([score_whole_draft(sts, y) for y in seasons], ignore_index=True)
    print("\nWhole draft, simulated from the first pick:")
    print(summary(whole).round(4).to_string())
    print(f"\n{WHOLE_DRAFT}, whole draft, predicted against real:")
    print(calibration(whole[whole["model"] == WHOLE_DRAFT]))
