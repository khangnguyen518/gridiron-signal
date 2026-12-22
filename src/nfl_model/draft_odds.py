"""Live draft odds: who is likely to still be there at your next two picks.

`nflm draft-odds` reads a Sleeper snake draft as it stands, works out who picks before you, and runs
`lasts.chance_to_last` with weights fit on the league's earlier drafts. `--at-pick` replays a draft from
an earlier point.
"""

import itertools

import numpy as np
import pandas as pd

from nfl_model import config, lasts, scout, sleeper
from nfl_model import lasts_backtest as bt


def next_turns(coming: list[int], mine: list[int]) -> list[int]:
    """My next pick, and the first one after it that others pick before. Two of my picks in a row are
    one decision, so the second is skipped."""
    order = {n: i for i, n in enumerate(coming)}
    later = [b for a, b in itertools.pairwise(mine) if order[b] > order[a] + 1]
    return mine[:1] + later[:1]


def percent(p: float) -> str:
    """A chance as text. The backtest does not support anything surer than 5% or 95%."""
    return "<5%" if p < 0.05 else ">95%" if p > 0.95 else f"{p:.0%}"


def pick_owners(draft: dict, traded: list[dict]) -> dict[int, tuple[int, int]]:
    """pick number -> (round, roster ID) for every pick of a snake draft, after trades."""
    teams, rounds = draft["settings"]["teams"], draft["settings"]["rounds"]
    flip = draft["settings"].get("reversal_round") or 0
    slot_roster = {int(k): v for k, v in draft["slot_to_roster_id"].items()}
    swaps = {(t["round"], t["roster_id"]): t["owner_id"] for t in traded}
    out = {}
    for rnd in range(1, rounds + 1):
        forward = (rnd % 2 == 1) != bool(flip and rnd >= flip)
        for i in range(teams):
            original = slot_roster[i + 1 if forward else teams - i]
            out[(rnd - 1) * teams + i + 1] = (rnd, swaps.get((rnd, original), original))
    return out


def odds(
    players: pd.DataFrame,
    picks: list[dict],
    owners: dict[int, tuple[int, int]],
    me: int,
    weights: np.ndarray,
    need,
    shock: float,
) -> tuple[pd.DataFrame, list[int]]:
    """Available players with the chance each is there at my `next_turns`, and those pick numbers.

    `picks` are the ones made, keepers included. The second chance assumes I take someone else first.
    """
    filled = {p["pick_no"] for p in picks}
    coming = [n for n in sorted(owners) if n not in filled]
    mine = next_turns(coming, [n for n in coming if owners[n][1] == me])
    if not mine:
        return pd.DataFrame(), []
    rosters = {rid: np.zeros(len(lasts.POS), dtype=int) for _, rid in owners.values()}
    taken = set()
    for p in picks:
        m = p["metadata"]
        name = f"{m.get('first_name', '')} {m.get('last_name', '')}"
        key = m.get("team") if m["position"] == "DEF" else scout.norm_name(name)
        taken.add(f"{key}|{m['position']}")
        if m["position"] in lasts.POS:
            rosters[p["roster_id"]][lasts.POS.index(m["position"])] += 1
    left = pd.Series([owners[n][1] for n in coming]).value_counts().to_dict()
    between = []
    for n in coming:
        rnd, rid = owners[n]
        early = rnd <= scout.EARLY_ROUNDS
        between.append({"member": rid, "pick": n, "left": left[rid], "early": early})
        left[rid] -= 1
    free = players[~players["key"].isin(taken)].reset_index(drop=True)
    for col, target in zip(("next", "after"), mine, strict=False):
        others = [b for b in between if b["pick"] < target and b["member"] != me]
        free[col] = lasts.chance_to_last(free, others, rosters, weights, need, shock=shock)
    return free, mine


def run(league_id: str, me: str | None, at_pick: int | None = None, top: int = 30) -> pd.DataFrame:
    """Print the best available players by ADP with their chances, for the league's current draft."""
    lg = sleeper.league(league_id)
    names = {u["display_name"].lower(): u["user_id"] for u in sleeper.users(league_id)}
    if not me or me.lower() not in names:
        raise SystemExit(f"Pass --user or set SLEEPER_USERNAME. Members: {', '.join(sorted(names))}")
    draft = sleeper.draft(lg["draft_id"])
    if draft["type"] != "snake":
        raise SystemExit(f"This is a {draft['type']} draft. Only snake drafts are supported.")
    if not draft.get("slot_to_roster_id") or not draft.get("draft_order"):
        raise SystemExit("The draft order is not set yet.")
    season, rosters = int(draft["season"]), sleeper.rosters(league_id)
    my_roster = next((r["roster_id"] for r in rosters if r["owner_id"] == names[me.lower()]), None)
    if my_roster is None:
        raise SystemExit(f"{me} has no team in this league.")

    picks = sleeper.draft_picks(lg["draft_id"])
    if at_pick:
        picks = [p for p in picks if p["pick_no"] < at_pick or p.get("is_keeper")]
    elif draft["status"] == "complete":
        raise SystemExit("The draft is over. Use --at-pick N to replay it from pick N.")
    if draft["status"] in ("drafting", "paused"):
        scout.save_draft_day_adp(season, scout.adp_rows(season, season))
    if draft["status"] != "complete":
        # keepers named on a roster but not placed in the draft yet
        listed = {str(p["player_id"]) for p in picks}
        info = sleeper.players()
        for r in rosters:
            for pid in r.get("keepers") or []:
                if pid not in listed and pid in info:
                    extra = {"pick_no": 0, "roster_id": r["roster_id"], "metadata": info[pid]}
                    picks.append({**extra, "player_id": pid, "is_keeper": True})

    _, past = bt.load(league_id)
    train = [c for y, s in past.items() if y < season for c in bt.choices(s)]
    if not train:
        raise SystemExit("No earlier draft in this league to learn from.")
    use, shock = bt.VARIANTS[bt.LIVE]
    need = lasts.slots(lg["roster_positions"])
    board, mine = odds(
        bt.pool(season, season), picks, pick_owners(draft, sleeper.traded_picks(lg["draft_id"])),
        my_roster, lasts.fit(train, use), need, shock,
    )  # fmt: skip
    if not mine:
        raise SystemExit("You have no picks left.")

    show = board.head(top)[["name", "position", "team", "adp"]].copy()
    for col, n in zip(("next", "after"), mine, strict=False):
        show[f"pick {n}"] = board[col].head(top).map(percent)
    print(f"Chance each player is still there at your next picks ({', '.join(map(str, mine))}).")
    print(show.to_string(index=False))
    out = config.OUTPUT_DIR / "lasts"
    out.mkdir(parents=True, exist_ok=True)
    board.to_csv(out / "draft_odds.csv", index=False)
    return board
