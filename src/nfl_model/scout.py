"""Draft scouting report: how each member of a Sleeper league drafts, from the league's past drafts.

`nflm scout` walks the league's `previous_league_id` chain, matches every pick to that season's ADP
(FantasyFootballCalculator, PPR), measures habits per member and draft, and writes a page and CSVs to
output/scout/. That folder is gitignored: it holds member names.

A member has at most a handful of drafts, so raw averages are mostly noise. Each habit is measured
against the league average of the same draft, then shrunk toward zero by how much members really differ
on it (`shrink`). A habit is reported only when its direction is likely real.
"""

import json
import re
import time
import unicodedata
from math import erf, sqrt
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from nfl_model import config, sleeper

ADP_URL = "https://fantasyfootballcalculator.com/api/v1/adp/ppr"
TEMPLATE = Path(__file__).with_name("scout.html")
PLACEHOLDER = "/*DATA*/null"
SKILL = config.POSITIONS
ADP_ROUNDS = 10  # reaches are judged here: later ADPs are too thin to call a pick a reach
EARLY_ROUNDS = 4
MAX_PASSED = 40  # one wild pick must not decide a member's average
MIN_CONFIDENCE = 0.9  # probability that a habit's direction is right, to report it
MIN_DRAFTS = 3

# habit -> (label, wording when above the league, wording when below, decimals, is a share)
HABITS = {
    "passed": ("Better-ADP players passed over per pick", "Reaches past ADP", "Sticks close to ADP", 1, 0),
    "rookies": ("Rookies drafted", "Drafts rookies", "Avoids rookies", 1, 0),
    "rb_early": (f"RB share of rounds 1-{EARLY_ROUNDS}", "Starts with RBs", "Waits on RBs", 0, 1),
    "wr_early": (f"WR share of rounds 1-{EARLY_ROUNDS}", "Starts with WRs", "Waits on WRs", 0, 1),
    "first_qb": ("Round of first QB", "Waits on QB", "Takes a QB early", 1, 0),
    "first_te": ("Round of first TE", "Waits on TE", "Takes a TE early", 1, 0),
    "n_qb": ("QBs on the roster", "Carries a backup QB", "Carries one QB", 1, 0),
    "n_rb": ("RBs on the roster", "Stocks up on RBs", "Light on RBs", 1, 0),
    "n_wr": ("WRs on the roster", "Stocks up on WRs", "Light on WRs", 1, 0),
    "n_te": ("TEs on the roster", "Carries a second TE", "Carries one TE", 1, 0),
    "def_round": ("Round of first defense", "Waits on defense", "Takes a defense early", 1, 0),
    "k_round": ("Round of kicker", "Waits on kicker", "Takes a kicker early", 1, 0),
}


def norm_name(name: str) -> str:
    """Lowercase letters only, no accents and no Jr./III, so names match across sites."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", ascii_name))


def adp_rows(season: int, current: int) -> list[dict]:
    """FantasyFootballCalculator's PPR ADP for one season: name, position, team, adp.

    A draft-day copy (`save_draft_day_adp`) wins when there is one: the site keeps updating a season's
    ADP after the league has drafted. Past seasons are cached for good, `current` for a day.
    """
    frozen = config.ADP_DIR / f"ffc_ppr_{season}.json"
    if frozen.exists():
        return json.loads(frozen.read_text())
    path = config.CACHE_DIR / f"ffc_adp_ppr_{season}.json"
    if path.exists() and (season < current or time.time() - path.stat().st_mtime < 24 * 3600):
        return json.loads(path.read_text())
    resp = requests.get(ADP_URL, params={"teams": 10, "year": season}, timeout=30)
    resp.raise_for_status()
    rows = resp.json()["players"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows))
    return rows


def save_draft_day_adp(season: int, rows: list[dict]) -> None:
    """Keep a season's ADP as it was on draft day. The first copy stays."""
    path = config.ADP_DIR / f"ffc_ppr_{season}.json"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows))


def adp(season: int, current: int) -> dict[tuple[str, str], float]:
    """(name, position) -> ADP for QB, RB, WR and TE."""
    return {
        (norm_name(r["name"]), r["position"]): r["adp"]
        for r in adp_rows(season, current)
        if r["position"] in SKILL
    }


def unlisted_keepers(league_id: str, picks: list[dict], rosters: list[dict]) -> list[dict]:
    """Keepers the draft does not show, as round 0 picks. Sleeper lists keepers as picks only from 2026.

    They are the players a roster lists as keepers, or holds in week 1, that nobody drafted or added.
    """
    drafted = {str(p["player_id"]) for p in picks}
    moves = [t for w in (0, 1) for t in sleeper.transactions(league_id, w) if t["status"] == "complete"]
    moved = {pid for t in moves for pid in (t.get("adds") or {})}
    held = {(pid, r["roster_id"]) for r in rosters for pid in r.get("keepers") or []}
    held |= {
        (pid, m["roster_id"])
        for m in sleeper.matchups(league_id, 1)
        for pid in m.get("players") or []
        if pid not in moved
    }
    players = sleeper.players()
    return [
        {
            "pick_no": 0,
            "round": 0,
            "roster_id": rid,
            "player_id": pid,
            "is_keeper": True,
            "metadata": {**(players.get(pid) or {}), "years_exp": None},
        }
        for pid, rid in sorted(held)
        if pid not in drafted
    ]


def draft_rows(season: int, picks: list[dict], adps: dict, owners: dict[int, str]) -> pd.DataFrame:
    """One draft as rows in pick order. `passed` counts the players with a better ADP still available.

    Kept players leave the pool before pick 1. `passed` is empty for keepers, kickers, defenses and
    players with no ADP.
    """
    rows = []
    for p in sorted(picks, key=lambda p: p["pick_no"]):
        m = p.get("metadata") or {}
        name = f"{m.get('first_name', '')} {m.get('last_name', '')}".strip()
        rows.append(
            {
                "season": season,
                "user_id": p.get("picked_by") or owners.get(p.get("roster_id")),
                "pick": p["pick_no"],
                "round": p["round"],
                "player_id": str(p["player_id"]),
                "player": name,
                "position": m.get("position"),
                "nfl_team": m.get("team"),
                "rookie": str(m.get("years_exp")) == "0",
                "keeper": bool(p.get("is_keeper")),
                "key": (norm_name(name), m.get("position")),
            }
        )
    df = pd.DataFrame(rows)
    df["adp"] = df["key"].map(adps).astype(float)
    pool = {k: v for k, v in adps.items() if k not in set(df.loc[df["keeper"], "key"])}
    passed = []
    for r in df.itertuples():
        own = pool.pop(r.key, None)
        passed.append(np.nan if own is None else sum(v < own for v in pool.values()))
    df["passed"] = passed
    return df.drop(columns="key")


def load(league_id: str) -> tuple[pd.DataFrame, dict[str, str]]:
    """Every completed draft in the league's history, and the current members (user_id -> name)."""
    members = {u["user_id"]: u["display_name"] for u in sleeper.users(league_id)}
    current, frames, lid = None, [], league_id
    while lid and lid != "0":
        lg = sleeper.league(lid)
        season = int(lg["season"])
        current = current or season
        done = [d for d in sleeper.drafts(lid) if d["status"] == "complete"]
        if done:
            rosters = sleeper.rosters(lid)
            owners = {r["roster_id"]: r.get("owner_id") for r in rosters}
            for d in done:
                picks = sleeper.draft_picks(d["draft_id"])
                if picks:
                    picks = picks + unlisted_keepers(lid, picks, rosters)
                    frames.append(draft_rows(season, picks, adp(season, current), owners))
        lid = lg.get("previous_league_id")
    if not frames:
        raise SystemExit("This league has no completed drafts on Sleeper yet.")
    return pd.concat(frames, ignore_index=True), members


def member_drafts(picks: pd.DataFrame) -> pd.DataFrame:
    """One row per member and draft, one column per habit. Roster counts include the keeper; the round
    of a first QB or TE is empty when the member kept one, since they had no need to draft it."""
    rows = []
    for (uid, season), g in picks.groupby(["user_id", "season"]):
        own = g[~g["keeper"]]
        kept = set(g.loc[g["keeper"], "position"])
        early = own[own["round"] <= EARLY_ROUNDS]["position"]
        judged = own.loc[own["round"] <= ADP_ROUNDS, "passed"].clip(upper=MAX_PASSED)

        def first(pos, own=own, kept=kept):
            return np.nan if pos in kept else own.loc[own["position"] == pos, "round"].min()

        count = g["position"].value_counts()
        rows.append(
            {
                "user_id": uid,
                "season": season,
                "passed": judged.mean(),
                "rookies": own["rookie"].sum(),
                "rb_early": (early == "RB").mean() if len(early) else np.nan,
                "wr_early": (early == "WR").mean() if len(early) else np.nan,
                "first_qb": first("QB"),
                "first_te": first("TE"),
                **{f"n_{p.lower()}": count.get(p, 0) for p in SKILL},
                "def_round": first("DEF"),
                "k_round": first("K"),
            }
        )
    return pd.DataFrame(rows)


def shrink(x: pd.DataFrame, min_drafts: int = MIN_DRAFTS) -> pd.DataFrame:
    """Empirical Bayes estimate of each member's gap to the league, from `user_id`, `season`, `value`.

    Gaps are taken within a season, so a league-wide change is nobody's habit. The spread between
    members (tau2) is what is left of the variance of member averages after the noise a member's own
    year-to-year swings explain. With tau2 = 0 every member gets the league average.
    """
    x = x.dropna(subset="value").copy()
    x["gap"] = x["value"] - x.groupby("season")["value"].transform("mean")
    g = x.groupby("user_id")["gap"]
    out = pd.DataFrame({"n": g.size(), "avg": x.groupby("user_id")["value"].mean(), "raw_gap": g.mean()})
    many = out["n"] >= min_drafts
    df = (out.loc[many, "n"] - 1).sum()
    sigma2 = (g.var(ddof=1)[many] * (out.loc[many, "n"] - 1)).sum() / df if df else np.nan
    tau2 = 0.0
    if many.sum() >= 3:
        tau2 = max(0.0, out.loc[many, "raw_gap"].var(ddof=1) - (sigma2 / out.loc[many, "n"]).mean())
    noise = sigma2 / out["n"]
    out["weight"] = tau2 / (tau2 + noise) if tau2 > 0 else 0.0
    out["gap"] = out["weight"] * out["raw_gap"]
    sd = np.sqrt(tau2 * (1 - out["weight"]))
    out["confidence"] = [
        0.5 if tau2 == 0 else 1.0 if s == 0 else 0.5 * (1 + erf(abs(m) / s / sqrt(2)))
        for m, s in zip(out["gap"], sd, strict=True)
    ]
    return out


def habits(drafts: pd.DataFrame) -> pd.DataFrame:
    """Every member and habit: average, league average of the same drafts, shrunk gap, confidence."""
    parts = []
    for h in HABITS:
        x = drafts[["user_id", "season"]].assign(value=drafts[h].astype(float))
        est = shrink(x).reset_index().assign(habit=h)
        est["league"] = est["avg"] - est["raw_gap"]
        parts.append(est)
    out = pd.concat(parts, ignore_index=True)
    out["reported"] = (out["confidence"] >= MIN_CONFIDENCE) & (out["n"] >= MIN_DRAFTS)
    return out


def holdout(drafts: pd.DataFrame) -> pd.Series:
    """Per habit, how much the shrunk gap from earlier drafts cuts the error on each later draft,
    against assuming the league average: 0.1 is a 10% smaller miss, below zero is worse than no habit.
    Empty when the league has too few drafts to test."""
    seasons = sorted(drafts["season"].unique())
    out = {}
    for h in HABITS:
        x = drafts[["user_id", "season"]].assign(value=drafts[h].astype(float)).dropna()
        base = model = 0.0
        for s in seasons[MIN_DRAFTS - 1 :]:
            earlier, now = x[x["season"] < s], x[x["season"] == s].set_index("user_id")["value"]
            if earlier["season"].nunique() < 2:
                continue
            gap = shrink(earlier, min_drafts=2)["gap"]
            actual = (now - now.mean()).reindex(gap.index).dropna()
            base += actual.abs().sum()
            model += (actual - gap[actual.index]).abs().sum()
        out[h] = 1 - model / base if base else np.nan
    return pd.Series(out)


def favorites(picks: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Players a member drafted in 3 or more seasons, and NFL teams they drafted from at least 2.5
    times as often as the league, in 3 or more seasons with 5 or more picks. Keepers do not count."""
    p = picks[~picks["keeper"] & picks["position"].isin(SKILL)]
    pl = p.groupby(["user_id", "player_id"]).agg(
        player=("player", "last"), times=("season", "nunique"), seasons=("season", lambda s: sorted(set(s)))
    )
    pl = pl[pl["times"] >= 3].reset_index().sort_values("times", ascending=False)
    tm = p.groupby(["user_id", "nfl_team"]).agg(picks=("pick", "size"), seasons=("season", "nunique"))
    tm = tm.reset_index()
    share = p["nfl_team"].value_counts(normalize=True)
    tm["expected"] = tm["user_id"].map(p.groupby("user_id").size()) * tm["nfl_team"].map(share)
    tm = tm[(tm["picks"] >= 5) & (tm["seasons"] >= 3) & (tm["picks"] >= 2.5 * tm["expected"])]
    return pl, tm.sort_values("picks", ascending=False)


def page_data(picks: pd.DataFrame, members: dict[str, str], me: str | None = None) -> dict:
    """Everything the page shows. Only current members get a card; everyone counts toward the league."""
    drafts = member_drafts(picks)
    hab, gain = habits(drafts), holdout(drafts)
    players, teams = favorites(picks)
    cards = []
    for uid, name in members.items():
        mine = drafts[drafts["user_id"] == uid].sort_values("season")
        h = hab[hab["user_id"] == uid].set_index("habit")
        cards.append(
            {
                "name": name,
                "you": bool(me) and name.lower() == me.lower(),
                "drafts": len(mine),
                "seasons": mine["season"].tolist(),
                "habits": {
                    k: {
                        "avg": h.at[k, "avg"],
                        "league": h.at[k, "league"],
                        "gap": h.at[k, "gap"],
                        "confidence": h.at[k, "confidence"],
                        "reported": bool(h.at[k, "reported"]),
                        "years": [None if pd.isna(v) else float(v) for v in mine[k]],
                    }
                    for k in HABITS
                    if k in h.index
                },
                "players": players.loc[players["user_id"] == uid, ["player", "seasons"]].to_dict("records"),
                "teams": teams.loc[teams["user_id"] == uid, ["nfl_team", "picks", "expected"]].to_dict(
                    "records"
                ),
            }
        )
    cards.sort(key=lambda c: (c["you"], -c["drafts"], c["name"].lower()))
    return {
        "built": pd.Timestamp.now(tz="UTC").isoformat(),
        "seasons": sorted(int(s) for s in picks["season"].unique()),
        "habits": {
            k: {
                **dict(zip(("label", "high", "low", "digits", "share"), v, strict=True)),
                "gain": None if pd.isna(gain[k]) else gain[k],
            }
            for k, v in HABITS.items()
        },
        "members": cards,
    }


def _plain(v: object) -> object:
    """numpy numbers for json."""
    return v.item() if isinstance(v, np.generic) else str(v)


def run(league_id: str, me: str | None = None) -> Path:
    """Build the report, print the habits worth knowing, and return the page's path."""
    picks, members = load(league_id)
    if me and me.lower() not in {n.lower() for n in members.values()}:
        raise SystemExit(f"No member named {me!r}. Members: {', '.join(sorted(members.values()))}")
    d = page_data(picks, members, me)
    out = config.OUTPUT_DIR / "scout"
    out.mkdir(parents=True, exist_ok=True)
    named = {**{u: u for u in picks["user_id"].dropna()}, **members}
    picks.assign(member=picks["user_id"].map(named)).to_csv(out / "picks.csv", index=False)
    hab = habits(member_drafts(picks))
    hab.assign(member=hab["user_id"].map(named)).to_csv(out / "habits.csv", index=False)
    # "<" escaped so no name can close the script tag
    blob = json.dumps(d, default=_plain).replace("<", "\\u003c")
    page = out / "scout.html"
    page.write_text(TEMPLATE.read_text(encoding="utf-8").replace(PLACEHOLDER, blob), encoding="utf-8")

    judged = picks[~picks["keeper"] & picks["position"].isin(SKILL) & (picks["round"] <= ADP_ROUNDS)]
    print(f"{len(d['seasons'])} drafts, {d['seasons'][0]} to {d['seasons'][-1]}. ", end="")
    print(f"ADP found for {judged['adp'].notna().mean():.0%} of picks in rounds 1-{ADP_ROUNDS}.")
    for m in d["members"]:
        found = [
            HABITS[k][1 if h["gap"] > 0 else 2]
            + f" ({h['avg']:.2g} vs {h['league']:.2g})"
            + ("" if (d["habits"][k]["gain"] or 0) > 0.005 else " [weak]")
            for k, h in m["habits"].items()
            if h["reported"]
        ]
        print(f"  {m['name']}{' (you)' if m['you'] else ''}, {m['drafts']} drafts: ", end="")
        print("; ".join(found) or "no clear habits")
    print("[weak]: this habit has not helped predict later drafts in this league.")
    print(f"Page: {page}")
    return page
