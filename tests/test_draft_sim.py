import json

import numpy as np
import pandas as pd
import pytest
from test_lasts import NEED, board, turn, weights

from nfl_model import config, draft_odds, draft_sim, lasts


def test_a_simulated_draft_never_picks_a_player_twice():
    upcoming = [turn(m, i + 1, left=5 - i // 4) for i, m in enumerate("abcd" * 5)]
    rosters = {m: np.zeros(6, dtype=int) for m in "abcd"}
    taken = lasts.simulate_draft(board(), upcoming, rosters, weights(log_adp=-2, outside=-9), NEED, 1.0, 300)
    assert taken.shape == (300, 20)
    for row in taken:
        inside = row[row < 30]
        assert len(set(inside)) == len(inside)
    assert rosters["a"].sum() == 0  # the caller's rosters are not changed


def test_whole_draft_agrees_with_the_next_turn_model():
    w = weights(log_adp=-2, outside=-9, second_qb=-3, is_qb=1, open_starter=1, overdue=1)
    upcoming = [turn("a", 4), turn("b", 5), turn("b", 6), turn("a", 7)]
    rosters = {"a": np.array([1, 0, 0, 0, 0, 0]), "b": np.zeros(6, dtype=int)}
    one = lasts.chance_to_last(board(), upcoming, rosters, w, NEED, shock=0.5, n_sims=20_000)
    taken = lasts.simulate_draft(board(), upcoming, rosters, w, NEED, 0.5, 20_000, seed=1)
    gone = np.bincount(taken.ravel(), minlength=31)[:30] / len(taken)
    assert 1 - gone == pytest.approx(one, abs=0.02)


def test_still_there_leaves_out_drafts_where_i_took_him():
    # two players, two sims: I take player 0 first in sim 0, someone else takes him second in sim 1
    taken = np.array([[0, 1], [1, 0]])
    there = lasts.still_there(taken, 2, np.array([True, False]))
    assert there[1].tolist() == [1.0, 1.0]
    after = lasts.still_there(np.array([[0, 1, 2], [2, 0, 2]]), 2, np.array([True, False, False]))
    assert after[2].tolist() == [0.0, 0.5]


def test_picks_in_a_row_are_one_turn():
    mine = np.array([False, True, True, False, True])
    upcoming = [{"pick": p} for p in (9, 10, 11, 12, 30)]
    starts = draft_sim.turn_starts(mine)
    assert starts == [1, 4]
    assert [draft_sim._label(upcoming, mine, i) for i in starts] == ["10 and 11", "30"]


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(draft_odds.sleeper, "traded_picks", lambda _: [])
    df = board()
    df["name"] = ["</script><b>x", *df["name"][1:]]
    df["key"] = [draft_odds.player_key(n, p, "KC") for n, p in zip(df["name"], df["position"], strict=True)]
    slots = {"1": 1, "2": 2, "3": 3}
    return draft_odds.LeagueDraft(
        draft={"draft_id": "1", "settings": {"teams": 3, "rounds": 3}, "slot_to_roster_id": slots},
        teams={"Me": 1, "You": 2, "Them": 3}, players=df, weights=weights(log_adp=-3, outside=-99),
        need=NEED, shock=0.0, unplaced_keepers=[], traded=[],
    )  # fmt: skip


def test_every_pick_gets_chances_and_the_page_is_safe(ready, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    d = draft_sim.simulate(ready, [], "Me", 500)
    assert [r["pick"] for r in d["picks"]] == list(range(1, 10))
    assert d["turns"] == ["1", "6 and 7"]
    assert (d["there"][0] == 1).all()
    for r in d["picks"]:
        assert r["share"].sum() == pytest.approx(1)
        assert sum(r["positions"]) == pytest.approx(1, abs=0.001)
    meta = {"first_name": "", "last_name": "Pb", "position": "WR", "team": "KC"}
    draft_sim.add_actual(d, [{"pick_no": 2, "metadata": meta}])
    assert d["picks"][1]["actual"]["p"] == pytest.approx(d["picks"][1]["share"][1], abs=1e-4)
    page = draft_sim.write_page(d | {"season": 2026, "start": 1, "replay": True}).read_text()
    assert page.count("</script>") == 1
    data = json.loads(page.split("const D=", 1)[1].split(";\n", 1)[0])
    likely = data["picks"][0]["likely"][0]
    assert data["players"][likely["i"]]["adp"] == 1.0


def test_no_picks_left_is_said_plainly(ready):
    meta = {"first_name": "", "last_name": "Zz", "position": "RB", "team": "KC"}
    made = [{"pick_no": n, "player_id": str(n), "roster_id": 1, "metadata": meta} for n in range(1, 10)]
    with pytest.raises(draft_odds.NotReady):
        draft_sim.simulate(ready, made, "Me", 10)


def test_overdue_grows_only_after_the_adp_has_passed():
    x = lasts.features(board(), np.zeros(6, dtype=int), 10, 5, True, NEED)
    late = pd.Series(x[:-1, lasts.FEATURES.index("overdue")])
    assert (late[:9] > 0).all()
    assert (late[9:] == 0).all()
