"""Finished and running games in the league tool (decision 0022)."""

import numpy as np
import pandas as pd
import pytest

from nfl_model.league import (
    apply_results,
    close_calls,
    discord_summary,
    max_win_lineup,
    optimal_lineup,
    waiver_targets,
)

NOW = pd.Timestamp("2026-12-26 16:00", tz="UTC")
SLOTS = ["RB", "FLEX", "K"]


def person(sid, name, position, team, proj):
    row = {"sleeper_id": sid, "name": name, "position": position, "team": team, "sleeper_team": team}
    return {
        **row,
        "proj": proj,
        "center": proj,
        "center_play": proj,
        "flag": "",
        "kickoff_utc": pd.NaT,
        "opponent": None,
    }


@pytest.fixture
def week():
    """BUF played yesterday, KC kicked off 105 minutes ago (half of 3.5 hours), TB plays tomorrow."""
    games = pd.DataFrame(
        {
            "team": ["BUF", "KC", "TB"],
            "opponent": ["DEN", "LV", "ATL"],
            "kickoff_utc": pd.to_datetime(
                ["2026-12-25 21:30", "2026-12-26 14:15", "2026-12-27 18:00"], utc=True
            ),
            "points_scored": [24.0, np.nan, np.nan],
        }
    )
    players = pd.DataFrame(
        [
            person("1", "Final Starter", "RB", "BUF", 15.0),
            person("2", "Final Bench", "RB", "BUF", 30.0),
            person("3", "Playing", "WR", "KC", 10.0),
            person("4", "Upcoming", "RB", "TB", 9.0),
            person("5", "Free Later", "RB", "TB", 12.0),
            person("6", "Free Done", "RB", "BUF", 25.0),
        ]
    )
    players[["p10", "p50", "p90"]] = players[["proj"] * 3].to_numpy()
    draws = np.tile(players["proj"].to_numpy(dtype=np.float32)[:, None], (1, 50))
    everyone = pd.DataFrame([person("7", "No Projection", "K", "BUF", 0.0)])
    everyone = everyone[["sleeper_id", "name", "position", "team", "sleeper_team"]]
    points = {"1": 4.2, "2": 33.0, "3": 6.0, "4": 0.0, "7": 8.0}
    out, draws = apply_results(players, draws, games, points, NOW, everyone)
    return out.assign(_i=range(len(out))), draws


def test_final_scores_replace_projections_and_draws(week):
    players, draws = week
    p = players.set_index("name")
    assert p["state"].to_dict() == {
        "Final Starter": "final",
        "Final Bench": "final",
        "Playing": "playing",
        "Upcoming": "",
        "Free Later": "",
        "Free Done": "final",
        "No Projection": "final",
    }
    assert p.loc["Final Starter", ["proj", "center", "p10", "p90"]].tolist() == [4.2] * 4
    assert np.allclose(draws[0], 4.2)
    assert p.at["Upcoming", "proj"] == 9.0
    assert np.allclose(draws[3], 9.0)


def test_a_running_game_adds_the_unplayed_share_to_points_so_far(week):
    players, draws = week
    assert players.set_index("name").at["Playing", "proj"] == pytest.approx(6.0 + 0.5 * 10.0)
    assert np.allclose(draws[2], 11.0)


def test_a_rostered_scorer_without_a_projection_gets_a_row(week):
    players, draws = week
    assert len(players) == len(draws) == 7
    assert players.set_index("name").at["No Projection", "proj"] == 8.0
    assert np.allclose(draws[6], 8.0)


def test_started_games_keep_their_slots_and_their_bench_stays_benched(week):
    players, _ = week
    roster = players[players["sleeper_id"].isin(["1", "2", "3", "4"])]
    # Set in Sleeper: the RB who finished with 4.2 in the FLEX, nobody at RB or K
    lineup = optimal_lineup(roster, SLOTS, ["0", "1", "0"]).set_index("slot")["name"]
    assert lineup["FLEX"] == "Final Starter"
    assert lineup["RB"] == "Upcoming"
    assert pd.isna(lineup["K"])


def test_no_swap_or_close_call_touches_a_started_game(week):
    players, draws = week
    roster = players[players["sleeper_id"].isin(["1", "2", "3", "4"])]
    lineup = optimal_lineup(roster, ["RB", "FLEX"], ["1", "4"])
    bench = roster[~roster["sleeper_id"].isin(lineup["sleeper_id"])]
    assert set(bench["name"]) == {"Final Bench", "Playing"}
    _, swaps, _ = max_win_lineup(lineup, bench, [4], draws, players)
    assert swaps == []
    assert close_calls(lineup, bench, [4], draws).empty


def test_waivers_skip_started_games_and_filled_positions(week, monkeypatch):
    players, _ = week
    monkeypatch.setattr("nfl_model.league.sleeper.trending_adds", dict)
    roster = players[players["sleeper_id"].isin(["1", "4", "7"])]
    lineup = optimal_lineup(roster, SLOTS, ["1", "4", "7"])
    free = waiver_targets(players, {"1", "2", "3", "4", "7"}, lineup)
    # Over the 9.0 still to play, not the final 4.2
    assert free[["name", "upgrade"]].to_numpy().tolist() == [["Free Later", 3.0]]
    closed = optimal_lineup(roster, ["RB"], ["1"])
    assert waiver_targets(players, {"1"}, closed).empty


def test_discord_marks_final_scores(week):
    players, _ = week
    lineup = optimal_lineup(players[players["sleeper_id"].isin(["1", "4"])], ["RB", "FLEX"], ["1", "4"])
    text = discord_summary("L", 2026, 16, lineup, pd.DataFrame(), pd.DataFrame({"upgrade": []}), [])
    assert "[Final]" in text
    assert "4.2- 4.2" not in text


def test_lines_stay_numeric_when_kalshi_is_down(monkeypatch):
    from nfl_model import live

    def down(games):
        raise live.requests.ConnectionError("down")

    monkeypatch.setattr(live.lines, "lines_for_games", down)
    row = {"game_id": "g", "season": 2026, "week": 16, "spread": 3.0, "total_line": 45.0}
    tg = pd.DataFrame(
        [
            {**row, "team": "TB", "opponent": "ATL", "is_home": True},
            {**row, "team": "ATL", "opponent": "TB", "is_home": False, "spread": -3.0},
        ]
    )
    wk, note = live.week_lines(tg, 2026, 16)
    assert note == "1 games from nflverse"
    assert wk["implied_points"].dtype == float
    assert wk["implied_points"].tolist() == [24.0, 21.0]
