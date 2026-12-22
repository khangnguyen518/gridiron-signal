import numpy as np
import pandas as pd
import pytest

from nfl_model import config, draft_odds, lasts, scout
from nfl_model import lasts_backtest as bt

NEED = lasts.slots(["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "FLEX", "K", "DEF", "BN", "BN"])


def board(n=30):
    pos = np.array([lasts.RB, lasts.WR, lasts.QB, lasts.TE])[np.arange(n) % 4]
    names = [f"P{'abcdefghijklmnopqrstuvwxyzABCDEFGH'[i]}" for i in range(n)]
    df = pd.DataFrame({"name": names, "pos": pos, "adp": np.arange(1.0, n + 1), "rookie": False})
    df["position"] = [lasts.POS[p] for p in pos]
    df["key"] = [f"p{i}|{p}" for i, p in enumerate(df["position"])]
    return df.assign(team="KC")


def weights(**kw):
    w = np.zeros(len(lasts.FEATURES))
    for k, v in kw.items():
        w[lasts.FEATURES.index(k)] = v
    return w


def turn(member, pick, left=10):
    return {"member": member, "pick": pick, "left": left, "early": True}


def test_slots_counts_starters_and_flex():
    starters, flex = NEED
    assert starters.tolist() == [1, 2, 2, 1, 1, 1]
    assert flex == 2


def test_better_adp_is_less_likely_to_last_and_every_pick_takes_one_player():
    between = [turn("a", 1), turn("b", 2), turn("c", 3)]
    rosters = {m: np.zeros(6, dtype=int) for m in "abc"}
    p = lasts.chance_to_last(board(), between, rosters, weights(log_adp=-3, outside=-99), NEED)
    assert p[0] < p[5] < p[25]
    assert (1 - p).sum() == pytest.approx(3)


def test_nobody_picks_before_me_means_everyone_lasts():
    assert (lasts.chance_to_last(board(), [], {}, weights(log_adp=-3), NEED) == 1).all()


def test_a_member_with_a_qb_leaves_qbs_and_remembers_a_simulated_pick():
    w = weights(log_adp=-3, second_qb=-50, outside=-99)
    has_qb = {"a": np.array([1, 0, 0, 0, 0, 0])}
    p = lasts.chance_to_last(board(), [turn("a", 1)], has_qb, w, NEED)
    assert (p[2::4] == 1).all()
    # with a pull toward QB, two picks in a row by one member still take only one of them
    w = weights(log_adp=-3, is_qb=60, second_qb=-120, outside=-99)
    empty = {"a": np.zeros(6, dtype=int)}
    p = lasts.chance_to_last(board(), [turn("a", 1), turn("a", 2)], empty, w, NEED)
    assert (1 - p[2::4]).sum() == pytest.approx(1)
    assert empty["a"].sum() == 0  # the caller's roster is not changed


def test_fit_recovers_the_pull_of_adp():
    rng, df = np.random.default_rng(0), board()
    true = weights(log_adp=-2.0, outside=-1.0)
    made = []
    for i in range(400):
        free = df.iloc[np.sort(rng.choice(30, 20, replace=False))]
        x = lasts.features(free, np.zeros(6, dtype=int), 1 + i % 60, 10, True, NEED)
        made.append((x, int((x @ true + rng.gumbel(size=len(x))).argmax())))
    w = lasts.fit(made, ["log_adp", "outside"])
    assert w[0] == pytest.approx(-2.0, abs=0.35)
    assert w[lasts.FEATURES.index("is_qb")] == 0


def drafted(rows):
    cols = ["pick", "round", "user_id", "player", "position", "keeper"]
    return pd.DataFrame(rows, columns=cols).assign(season=2025, nfl_team="KC")


def test_states_hold_only_what_was_known_before_each_pick():
    df = board(4)
    df["key"] = ["pa|RB", "pb|WR", "pc|QB", "pd|TE"]
    d = drafted(
        [(0, 0, "v", "Pa", "RB", True), (1, 1, "u", "Pb", "WR", False), (2, 1, "v", "Pd", "TE", False)]
    )
    first, second = bt.states(d, df, NEED, {})
    assert first["free"].tolist() == [False, True, True, True]
    assert first["rosters"]["v"].tolist() == [0, 1, 0, 0, 0, 0]
    assert first["rosters"]["u"].sum() == 0
    assert second["free"].tolist() == [False, False, True, True]
    assert second["took"] == 3


def test_habit_gaps_ignore_the_draft_being_predicted(monkeypatch):
    seen = []
    monkeypatch.setattr(
        scout, "member_drafts", lambda p: seen.append(p["season"].max()) or (_ for _ in ()).throw(KeyError)
    )
    with pytest.raises(KeyError):
        bt.habit_gaps(pd.DataFrame({"season": [2022, 2023, 2024, 2025]}), 2025)
    assert seen == [2024]


def test_pick_owners_snake_reversal_and_trades():
    d = {"settings": {"teams": 3, "rounds": 3}, "slot_to_roster_id": {"1": 1, "2": 2, "3": 3}}
    plain = draft_odds.pick_owners(d, [])
    assert [plain[n][1] for n in range(1, 10)] == [1, 2, 3, 3, 2, 1, 1, 2, 3]
    swap = draft_odds.pick_owners(d, [{"round": 2, "roster_id": 3, "owner_id": 1}])
    assert swap[4] == (2, 1)
    d["settings"]["reversal_round"] = 3
    assert [draft_odds.pick_owners(d, [])[n][1] for n in range(7, 10)] == [3, 2, 1]


def test_odds_skip_filled_keeper_picks_and_my_own():
    d = {"settings": {"teams": 3, "rounds": 3}, "slot_to_roster_id": {"1": 1, "2": 2, "3": 3}}
    df = board()
    df["key"] = [f"{scout.norm_name(n)}|{p}" for n, p in zip(df["name"], df["position"], strict=True)]
    meta = {"first_name": "", "last_name": "Pa", "position": "RB", "team": "KC"}
    picks = [
        {"pick_no": 1, "roster_id": 1, "metadata": meta},
        {"pick_no": 3, "roster_id": 3, "metadata": {**meta, "last_name": "Pb", "position": "WR"}},
    ]
    out, mine = draft_odds.odds(
        df, picks, draft_odds.pick_owners(d, []), 2, weights(log_adp=-3, outside=-99), NEED, 0.0
    )
    assert mine == [2, 5]
    assert len(out) == 28
    assert (out["next"] == 1).all()  # I am on the clock
    assert (1 - out["after"]).sum() == pytest.approx(1)  # pick 3 is a keeper, only pick 4 is left


def test_back_to_back_picks_count_as_one_turn():
    assert draft_odds.next_turns(list(range(21, 60)), [30, 31, 50, 51]) == [30, 50]
    assert draft_odds.next_turns([1, 2, 4], [2, 4]) == [2]  # pick 3 is already filled
    assert draft_odds.next_turns([5], []) == []


def test_percent_does_not_claim_certainty():
    assert [draft_odds.percent(p) for p in (0.0, 0.5, 1.0)] == ["<5%", "50%", ">95%"]


def test_draft_day_adp_wins_and_is_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ADP_DIR", tmp_path)
    scout.save_draft_day_adp(2030, [{"name": "A", "position": "RB", "adp": 1.0}])
    scout.save_draft_day_adp(2030, [])
    assert scout.adp(2030, 2030) == {("a", "RB"): 1.0}


def test_update_adds_unplaced_keepers_and_survives_a_failed_trade_read(monkeypatch):
    df = board()
    df["key"] = [draft_odds.player_key(n, p, "KC") for n, p in zip(df["name"], df["position"], strict=True)]
    meta = {"first_name": "", "last_name": "Pa", "position": "RB", "team": "KC"}
    d = {
        "draft_id": "1",
        "settings": {"teams": 3, "rounds": 3},
        "slot_to_roster_id": {"1": 1, "2": 2, "3": 3},
    }
    ready = draft_odds.LeagueDraft(
        draft=d, teams={"Me": 2}, players=df, weights=weights(log_adp=-3, outside=-99), need=NEED,
        shock=0.0, traded=[],
        unplaced_keepers=[{"pick_no": 0, "roster_id": 1, "player_id": "a", "metadata": meta}],
    )  # fmt: skip
    trade = [{"round": 1, "roster_id": 3, "owner_id": 2}]
    monkeypatch.setattr(draft_odds.sleeper, "traded_picks", lambda _: trade)
    out, mine = ready.update([], "Me")
    assert mine == [2, 5]  # picks 2 and 3 in a row are one turn
    assert draft_odds.player_key("Pa", "RB", "KC") not in set(out["key"])

    def down(_):
        raise draft_odds.requests.ConnectionError

    monkeypatch.setattr(draft_odds.sleeper, "traded_picks", down)
    assert ready.update([], "Me")[1] == [2, 5]
