"""Live draft odds: who is likely to still be there at your next two picks.

`prepare` does the slow part once: the league's earlier drafts, the weights fit on them, and this
season's ADP. `LeagueDraft.update` then turns the picks made so far into chances, fast enough to run
after every pick. `nflm draft-odds` and the draft board's Live Draft tab (`draft/`) both use them.
"""

import itertools
from dataclasses import dataclass

import numpy as np
import pandas as pd
import requests

from nfl_model import config, lasts, scout, sleeper
from nfl_model import lasts_backtest as bt


class NotReady(Exception):
    """The odds cannot be worked out yet. The message says why, for the person drafting."""


def player_key(name: str, position: str, team: str | None) -> str:
    """The key used in `lasts_backtest.pool`: defenses by team, everyone else by name."""
    return f"{team if position == 'DEF' else scout.norm_name(name)}|{position}"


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


def board(
    players: pd.DataFrame, picks: list[dict], owners: dict[int, tuple[int, int]]
) -> tuple[pd.DataFrame, list[dict], dict[int, np.ndarray]]:
    """The draft as it stands: players still available, the picks to come, and rosters by position."""
    rosters = {rid: np.zeros(len(lasts.POS), dtype=int) for _, rid in owners.values()}
    taken = set()
    for p in picks:
        m = p["metadata"]
        name = f"{m.get('first_name', '')} {m.get('last_name', '')}"
        taken.add(player_key(name, m["position"], m.get("team")))
        if m["position"] in lasts.POS:
            rosters[p["roster_id"]][lasts.POS.index(m["position"])] += 1
    filled = {p["pick_no"] for p in picks}
    coming = [n for n in sorted(owners) if n not in filled]
    left = pd.Series([owners[n][1] for n in coming], dtype=int).value_counts().to_dict()
    upcoming = []
    for n in coming:
        rnd, rid = owners[n]
        early = rnd <= scout.EARLY_ROUNDS
        upcoming.append({"member": rid, "pick": n, "round": rnd, "left": left[rid], "early": early})
        left[rid] -= 1
    return players[~players["key"].isin(taken)].reset_index(drop=True), upcoming, rosters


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
    free, upcoming, rosters = board(players, picks, owners)
    coming = [u["pick"] for u in upcoming]
    mine = next_turns(coming, [u["pick"] for u in upcoming if u["member"] == me])
    if not mine:
        return pd.DataFrame(), []
    for col, target in zip(("next", "after"), mine, strict=False):
        others = [b for b in upcoming if b["pick"] < target and b["member"] != me]
        free[col] = lasts.chance_to_last(free, others, rosters, weights, need, shock=shock)
    return free, mine


@dataclass
class LeagueDraft:
    """One league's draft, ready for `update` after each pick."""

    draft: dict
    teams: dict[str, int]  # member name -> roster ID
    players: pd.DataFrame
    weights: np.ndarray
    need: tuple[np.ndarray, int]
    shock: float
    unplaced_keepers: list[dict]
    traded: list[dict]

    def update(self, picks: list[dict], member: str) -> tuple[pd.DataFrame, list[int]]:
        """`odds` for one member, given the picks made so far. Trades made mid-draft count."""
        picks, owners = self.now(picks)
        me = self.teams[member]
        return odds(self.players, picks, owners, me, self.weights, self.need, self.shock)

    def now(self, picks: list[dict]) -> tuple[list[dict], dict[int, tuple[int, int]]]:
        """The picks with keepers added, and who owns every pick after the latest trades."""
        try:
            self.traded = sleeper.traded_picks(self.draft["draft_id"])
        except requests.RequestException:
            pass  # keep the last known trades: stale beats nothing with a pick clock running
        listed = {str(p["player_id"]) for p in picks}
        picks = picks + [k for k in self.unplaced_keepers if k["player_id"] not in listed]
        return picks, pick_owners(self.draft, self.traded)


def team_names(league_id: str) -> dict[str, int]:
    """Member name -> roster ID, for members with a team."""
    owned = {r["owner_id"]: r["roster_id"] for r in sleeper.rosters(league_id)}
    users = sleeper.users(league_id)
    return {u["display_name"]: owned[u["user_id"]] for u in users if u["user_id"] in owned}


def prepare(league_id: str, variant: str = bt.LIVE) -> LeagueDraft:
    """Everything `update` needs for the league's current draft, with one of the backtest's models.
    Raises NotReady with the reason."""
    lg = sleeper.league(league_id)
    draft = sleeper.draft(lg["draft_id"])
    if draft["type"] != "snake":
        raise NotReady(f"This is a {draft['type']} draft. Only snake drafts are supported.")
    if not draft.get("slot_to_roster_id") or not draft.get("draft_order"):
        raise NotReady("The draft order is not set yet.")
    season, picks = int(draft["season"]), sleeper.draft_picks(lg["draft_id"])
    keepers = []
    if draft["status"] != "complete":
        # Sleeper can still say pre_draft after picks are in, so look at the picks too
        if draft["status"] in ("drafting", "paused") or any(not p.get("is_keeper") for p in picks):
            scout.save_draft_day_adp(season, scout.adp_rows(season, season))
        # keepers named on a roster but not placed in the draft yet
        info = sleeper.players()
        keepers = [
            {"pick_no": 0, "roster_id": r["roster_id"], "player_id": pid, "metadata": info[pid]}
            for r in sleeper.rosters(league_id)
            for pid in r.get("keepers") or []
            if pid in info
        ]
    _, past = bt.load(league_id)
    train = [c for y, s in past.items() if y < season for c in bt.choices(s)]
    if not train:
        raise NotReady("No earlier draft in this league to learn from.")
    use, shock = bt.VARIANTS[variant]
    return LeagueDraft(
        draft=draft,
        teams=team_names(league_id),
        players=bt.pool(season, season),
        weights=lasts.fit(train, use),
        need=lasts.slots(lg["roster_positions"]),
        shock=shock,
        unplaced_keepers=keepers,
        traded=[],
    )


def run(league_id: str, me: str | None, at_pick: int | None = None, top: int = 30) -> pd.DataFrame:
    """Print the best available players by ADP with their chances. `at_pick` replays from that pick."""
    names = {n.lower(): n for n in team_names(league_id)}
    if not me or me.lower() not in names:
        raise SystemExit(f"Pass --user or set SLEEPER_USERNAME. Members: {', '.join(sorted(names))}")
    try:
        ready = prepare(league_id)
    except NotReady as e:
        raise SystemExit(str(e)) from None
    picks = sleeper.draft_picks(ready.draft["draft_id"])
    if at_pick:
        picks = [p for p in picks if p["pick_no"] < at_pick or p.get("is_keeper")]
    elif ready.draft["status"] == "complete":
        raise SystemExit("The draft is over. Use --at-pick N to replay it from pick N.")
    chances, mine = ready.update(picks, names[me.lower()])
    if not mine:
        raise SystemExit("You have no picks left.")

    show = chances.head(top)[["name", "position", "team", "adp"]].copy()
    for col, n in zip(("next", "after"), mine, strict=False):
        show[f"pick {n}"] = chances[col].head(top).map(percent)
    print(f"Chance each player is still there at your next picks ({', '.join(map(str, mine))}).")
    print(show.to_string(index=False))
    out = config.OUTPUT_DIR / "lasts"
    out.mkdir(parents=True, exist_ok=True)
    chances.to_csv(out / "draft_odds.csv", index=False)
    return chances
