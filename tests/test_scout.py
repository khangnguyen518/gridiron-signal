import json

import numpy as np
import pandas as pd
import pytest

from nfl_model import config, scout


def pick(no, user, name, pos="RB", rnd=1, keeper=False, exp=3, team="KC", **extra):
    first, last = name.split(" ", 1)
    meta = {"first_name": first, "last_name": last, "position": pos, "team": team, "years_exp": exp}
    return {
        "pick_no": no, "round": rnd, "picked_by": user, "roster_id": 1, "player_id": name,
        "is_keeper": keeper, "metadata": meta, **extra,
    }  # fmt: skip


ADPS = {("aone", "RB"): 1.0, ("btwo", "RB"): 2.0, ("cthree", "WR"): 3.0, ("dfour", "WR"): 4.0}


def test_norm_name_matches_across_sites():
    assert scout.norm_name("Kenneth Walker III") == scout.norm_name("Kenneth Walker")
    assert scout.norm_name("Ja'Marr Chase") == "jamarrchase"
    assert scout.norm_name("Odell Beckham Jr.") == "odellbeckham"


def test_passed_counts_only_better_players_still_available():
    picks = [pick(2, "u", "A One"), pick(1, "v", "C Three", "WR"), pick(3, "v", "D Four", "WR")]
    df = scout.draft_rows(2025, picks, ADPS, {})
    # C over A and B, then A is the best left, then D over B only
    assert df["passed"].tolist() == [2, 0, 1]


def test_keepers_are_not_available_and_not_judged():
    picks = [pick(1, "u", "C Three", "WR"), pick(9, "v", "A One", keeper=True)]
    df = scout.draft_rows(2025, picks, ADPS, {})
    assert df["passed"].iloc[0] == 1  # only B: A was kept
    assert np.isnan(df["passed"].iloc[1])


def test_player_without_adp_is_not_judged_and_autopick_goes_to_the_roster_owner():
    df = scout.draft_rows(2025, [pick(1, "", "No Body")], ADPS, {1: "owner"})
    assert np.isnan(df["passed"].iloc[0])
    assert df["user_id"].iloc[0] == "owner"


def test_member_drafts_ignore_keepers_except_in_roster_counts():
    picks = [
        pick(1, "u", "A One", exp=0),
        pick(2, "u", "Q Kept", "QB", rnd=2, keeper=True, exp=0),
        pick(3, "u", "Q Later", "QB", rnd=9),
    ]
    row = scout.member_drafts(scout.draft_rows(2025, picks, ADPS, {})).iloc[0]
    assert row["rookies"] == 1
    assert row["n_qb"] == 2
    assert np.isnan(row["first_qb"])
    assert row["rb_early"] == 1.0


def history(values):
    """values: user -> one value per season from 2022."""
    return pd.DataFrame(
        [{"user_id": u, "season": 2022 + i, "value": v} for u, vs in values.items() for i, v in enumerate(vs)]
    )


def test_shrink_keeps_a_steady_habit_and_pulls_one_draft_harder():
    est = scout.shrink(
        history({"a": [9, 8, 9, 8], "b": [5, 5, 4, 5], "c": [5, 4, 5, 5], "d": [1, 2, 1, 1], "new": [9]})
    )
    assert est.loc["a", "confidence"] > 0.9
    assert 0 < est.loc["a", "gap"] < est.loc["a", "raw_gap"]
    assert est.loc["new", "weight"] < est.loc["a", "weight"]


def test_shrink_gives_everyone_the_league_average_when_members_do_not_differ():
    est = scout.shrink(history({"a": [1, 9, 1, 9], "b": [9, 1, 9, 1], "c": [5, 5, 5, 5]}))
    assert (est["gap"] == 0).all()
    assert (est["confidence"] == 0.5).all()


def test_a_league_wide_change_is_not_a_habit():
    est = scout.shrink(history({"a": [1, 5, 9], "b": [1, 5, 9], "c": [1, 5, 9]}))
    assert (est["gap"] == 0).all()


def league_picks(seasons):
    rows = []
    for s in seasons:
        for i, u in enumerate("abcd"):
            for rnd in range(1, 5):
                # user a always takes the same rookie first, from the same team
                name = "Same Guy" if (u, rnd) == ("a", 1) else f"P{s}{u} {rnd}"
                rows.append(pick(rnd * 10 + i, u, name, rnd=rnd, exp=0 if u == "a" else 5, team=f"T{i}"))
        yield scout.draft_rows(s, rows[-16:], ADPS, {})


def test_holdout_rewards_a_repeated_habit_and_is_empty_without_history():
    drafts = scout.member_drafts(pd.concat(league_picks(range(2022, 2027))))
    assert scout.holdout(drafts)["rookies"] > 0.5
    assert scout.holdout(drafts[drafts["season"] == 2022]).isna().all()


def test_favorites_need_three_seasons():
    players, _ = scout.favorites(pd.concat(league_picks([2022, 2023, 2024])))
    assert players["player"].tolist() == ["Same Guy"]
    assert scout.favorites(pd.concat(league_picks([2022, 2023])))[0].empty


def test_run_writes_a_safe_page_and_reports_nothing_for_a_new_member(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    picks = pd.concat(league_picks(range(2022, 2027)), ignore_index=True)
    members = {"a": "</script><b>x", "b": "Bee", "z": "New One"}
    monkeypatch.setattr(scout, "load", lambda _: (picks, members))
    page = scout.run("1", "bee").read_text()
    assert page.count("</script>") == 1
    blob = page.split("const D=", 1)[1].split(";\n", 1)[0]
    cards = {m["name"]: m for m in json.loads(blob)["members"]}
    assert cards["Bee"]["you"]
    assert cards["</script><b>x"]["habits"]["rookies"]["reported"]
    assert cards["New One"]["drafts"] == 0
    assert "New One, 0 drafts: no clear habits" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        scout.run("1", "nobody")


def test_unlisted_keepers_are_held_in_week_1_but_never_drafted_or_added(monkeypatch):
    held = [{"roster_id": 1, "players": ["drafted", "kept", "added"]}]
    monkeypatch.setattr(scout.sleeper, "matchups", lambda *_: held)
    added = [{"status": "complete", "adds": {"added": 1}}, {"status": "failed", "adds": {"kept": 1}}]
    monkeypatch.setattr(scout.sleeper, "transactions", lambda *_: added)
    info = {"kept": {"first_name": "K", "last_name": "Ept", "position": "RB"}}
    monkeypatch.setattr(scout.sleeper, "players", lambda: info)
    out = scout.unlisted_keepers("1", [{"player_id": "drafted"}], [{"roster_id": 1, "keepers": None}])
    assert [(k["player_id"], k["roster_id"], k["is_keeper"]) for k in out] == [("kept", 1, True)]
