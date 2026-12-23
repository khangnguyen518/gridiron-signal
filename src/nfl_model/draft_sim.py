"""Simulate the rest of a Sleeper draft many times: probabilities for every pick.

`nflm draft-sim` plays the draft out from where it stands, every member picking like the league has in
past drafts, and writes a page to output/lasts/draft_sim.html: who is likely to be there at each of your
picks, and who is likely to go at every pick. A finished draft is replayed from its first pick, or from
`--at-pick`, next to what really happened. Your own picks are simulated like anyone else's.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from nfl_model import config, lasts, sleeper
from nfl_model import draft_odds as do
from nfl_model import lasts_backtest as bt

TEMPLATE = Path(__file__).with_name("draft_sim.html")
PLACEHOLDER = "/*DATA*/null"
N_SIMS = 10_000
TOP = 5  # likely players listed per pick
BOARD = 150  # players in the page's table


def pick_table(taken: np.ndarray, players: pd.DataFrame, upcoming: list[dict], top: int = TOP) -> list[dict]:
    """Per upcoming pick: the likeliest players, and the chance of each position."""
    n = len(players)
    pos = np.append(players["pos"].to_numpy(), len(lasts.POS))
    out = []
    for i, u in enumerate(upcoming):
        share = np.bincount(taken[:, i], minlength=n + 1) / len(taken)
        best = [j for j in np.argsort(-share[:n], kind="stable")[:top] if share[j] > 0]
        by_pos = np.bincount(pos, weights=share, minlength=len(lasts.POS) + 1)
        out.append(
            {
                "pick": u["pick"],
                "round": u["round"],
                "roster": u["member"],
                "likely": [{"i": int(j), "p": round(float(share[j]), 4)} for j in best],
                "positions": [round(float(v), 4) for v in by_pos[: len(lasts.POS)]],
                "share": share,
            }
        )
    return out


def _label(upcoming: list[dict], mine: np.ndarray, start: int) -> str:
    """A turn's pick numbers: "30" or "30 and 31"."""
    end = start
    while end + 1 < len(mine) and mine[end + 1]:
        end += 1
    return " and ".join(str(upcoming[i]["pick"]) for i in range(start, end + 1))


def turn_starts(mine: np.ndarray) -> list[int]:
    """Where each of my turns starts. Picks in a row are one turn: nobody else picks in between."""
    return [i for i in np.flatnonzero(mine) if i == 0 or not mine[i - 1]]


def simulate(ready: do.LeagueDraft, picks: list[dict], me: str, n_sims: int = N_SIMS) -> dict:
    """The page's numbers for one member, from the picks made so far."""
    picks, owners = ready.now(picks)
    players, upcoming, rosters = do.board(ready.players, picks, owners)
    mine = np.array([u["member"] == ready.teams[me] for u in upcoming])
    if not mine.any():
        raise do.NotReady("You have no picks left.")
    taken = lasts.simulate_draft(players, upcoming, rosters, ready.weights, ready.need, ready.shock, n_sims)
    starts = turn_starts(mine)
    there = lasts.still_there(taken, len(players), mine)[starts]
    names = {rid: name for name, rid in ready.teams.items()}
    table = pick_table(taken, players, upcoming)
    for row in table:
        row["member"] = names.get(row["roster"], f"Team {row['roster']}")
        row["mine"] = row.pop("roster") == ready.teams[me]
    return {
        "sims": n_sims,
        "me": me,
        "turns": [_label(upcoming, mine, i) for i in starts],
        "players": [
            {"name": p.name, "pos": p.position, "team": p.team, "adp": p.adp, "key": p.key}
            for p in players.itertuples(index=False)
        ],
        "there": there,
        "picks": table,
    }


def add_actual(d: dict, made: list[dict]) -> None:
    """For a replay: who really went at each pick, and the chance the simulation gave it."""
    index = {p["key"]: i for i, p in enumerate(d["players"])}
    real = {p["pick_no"]: p for p in made}
    for row in d["picks"]:
        p = real.get(row["pick"])
        if p:
            m = p["metadata"]
            name = f"{m.get('first_name', '')} {m.get('last_name', '')}".strip()
            i = index.get(do.player_key(name, m["position"], m.get("team")))
            chance = None if i is None else round(float(row["share"][i]), 4)
            row["actual"] = {"name": name, "pos": m["position"], "p": chance}


def write_page(d: dict) -> Path:
    """Fill the template. Players past the page's table are kept only if a pick lists them."""
    listed = {x["i"] for r in d["picks"] for x in r["likely"]}
    keep = [i for i in range(len(d["players"])) if i < BOARD or i in listed]
    new = {old: i for i, old in enumerate(keep)}
    data = {
        **d,
        "players": [
            {k: v for k, v in d["players"][i].items() if k != "key"}
            | {"there": [round(float(v), 3) for v in d["there"][:, i]]}
            for i in keep
        ],
        "picks": [
            {k: v for k, v in r.items() if k != "share"}
            | {"likely": [{"i": new[x["i"]], "p": x["p"]} for x in r["likely"]]}
            for r in d["picks"]
        ],
        "built": pd.Timestamp.now(tz="UTC").isoformat(),
    }
    del data["there"]
    # "<" escaped so no name can close the script tag
    blob = json.dumps(data).replace("<", "\\u003c")
    out = config.OUTPUT_DIR / "lasts" / "draft_sim.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(TEMPLATE.read_text(encoding="utf-8").replace(PLACEHOLDER, blob), encoding="utf-8")
    return out


def run(league_id: str, me: str | None, at_pick: int | None = None, n_sims: int = N_SIMS) -> Path:
    """Simulate, print your picks, write the page and return its path."""
    names = {n.lower(): n for n in do.team_names(league_id)}
    if not me or me.lower() not in names:
        raise SystemExit(f"Pass --user or set SLEEPER_USERNAME. Members: {', '.join(sorted(names))}")
    try:
        ready = do.prepare(league_id, bt.WHOLE_DRAFT)
        made = sleeper.draft_picks(ready.draft["draft_id"])
        over = ready.draft["status"] == "complete"
        start = at_pick or (1 if over else None)
        picks = [p for p in made if p["pick_no"] < start or p.get("is_keeper")] if start else made
        d = simulate(ready, picks, names[me.lower()], n_sims)
    except do.NotReady as e:
        raise SystemExit(str(e)) from None
    if start:
        add_actual(d, made)
    d |= {"season": int(ready.draft["season"]), "start": d["picks"][0]["pick"], "replay": bool(start)}

    print(
        f"{n_sims:,} simulated drafts from pick {d['start']}. Best players likely to be there at your picks:"
    )
    for turn, there in zip(d["turns"], d["there"], strict=True):
        best = [i for i in range(len(there)) if there[i] >= 0.25][:TOP]
        shown = ", ".join(f"{d['players'][i]['name']} {do.percent(there[i])}" for i in best)
        print(f"  {'Picks' if ' and ' in turn else 'Pick'} {turn}: {shown}")
    page = write_page(d)
    print(f"Page: {page}")
    return page
