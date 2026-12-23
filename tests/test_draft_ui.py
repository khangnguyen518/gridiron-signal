"""The draft board's look-and-feel helpers. Needs the `draft` dependency group: `uv run --group draft pytest`."""

import sys
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("dash")
sys.path.insert(0, str(Path(__file__).parents[1] / "draft" / "dashboard_app"))
import ui

POSITIONS = ui.order_positions(["WR", "DEF", "QB", "K", "TE", "RB"])


def test_position_chips_stand_for_the_right_positions():
    assert POSITIONS == ["QB", "RB", "WR", "TE", "K", "DEF"]
    assert ui.positions_for("TE", POSITIONS) == ["TE"]
    assert ui.positions_for("Flex", POSITIONS) == ["RB", "WR", "TE"]
    assert ui.positions_for("All", POSITIONS) == ui.positions_for(None, POSITIONS) == POSITIONS


def test_every_view_starts_with_the_player_and_everything_has_each_column_once():
    views = ui.board_columns(2025)
    assert all(cols[0]["id"] == "full_name" for cols in views.values())
    everything = [c["id"] for c in views["Everything"]]
    assert len(everything) == len(set(everything)) == 22
    assert {c["id"] for cols in views.values() for c in cols} == set(everything)


def test_keepers_from_later_rounds_are_not_latest_picks():
    picks = [
        {"pick_no": 1},
        {"pick_no": 2, "is_keeper": True},
        {"pick_no": 3},
        {"pick_no": 80, "is_keeper": True},
    ]
    assert [p["pick_no"] for p in ui.picks_so_far(picks)] == [3, 2, 1]
    assert ui.picks_so_far([{"pick_no": 80, "is_keeper": True}]) == []


def test_tiers_are_in_order_with_bars_from_zero():
    df = pd.DataFrame(
        {"full_name": ["C", "A", "B"], "projected_points": [10.0, 20.0, 19.0], "position_tier": [2, 1, 1],
         "position_rank": [3, 1, 2]}
    )  # fmt: skip
    first, second = ui.tier_list(df)
    buttons = first.children[1].children
    assert [b.id["index"] for b in buttons] == ["A", "B"]
    assert [b.style["--v"] for b in buttons] == [1.0, 0.95]
    assert second.children[1].children[0].style["--v"] == 0.5
    assert second.children[0].children[1].children == "10.0 a game"


def test_flex_tiers_run_across_positions():
    df = pd.DataFrame(
        {"full_name": ["Q", "R1", "W1", "T1", "R2", "none"], "position": ["QB", "RB", "WR", "TE", "RB", "WR"],
         "projected_points": [25.0, 20.0, 19.8, 19.0, 18.9, None], "position_rank": [1, 1, 1, 1, 2, 2],
         "position_tier": [1, 1, 1, 1, 2, 2]}
    )  # fmt: skip
    flex = ui.flex_tiers(df)
    assert list(flex["full_name"]) == ["R1", "W1", "T1", "R2"]
    assert list(flex["position_tier"]) == [1, 1, 2, 2]
    assert list(flex["label"]) == ["RB1", "WR1", "TE1", "RB2"]
    first = ui.tier_list(flex)[0].children[1].children
    assert [b.id["index"] for b in first] == ["R1", "W1"]
    assert first[0].children[0].children[1].children == " RB1"
    assert list(df["position_tier"]) == [1, 1, 1, 1, 2, 2]


def test_every_board_column_is_explained():
    everything = ui.board_columns(2025)["Everything"]
    assert [c["id"] for c in everything if c["id"] not in ui.HELP] == ["full_name", "team"]
    shown = ui.table("t", everything, help={"vorp": "other"}).children
    assert shown.tooltip_header["injury_rate"] == ui.HELP["injury_rate"]
    assert shown.tooltip_header["vorp"] == "other" != ui.HELP["vorp"]
    assert len(ui.glossary(everything).children[1].children) == len(everything) - 2


def test_player_card_shows_the_season_and_skips_missed_weeks():
    nan = float("nan")
    weeks = pd.DataFrame(
        {
            "week": [1, 2, 3, 5],
            "actual_points": [10.0, nan, 20.0, -1.0],
            "projected_points": [12.0, nan, 14.0, 15.0],
        }
    )
    seasons = pd.DataFrame(
        {"season": [2025, 2026], "points_per_game": [9.0, 9.7], "positional_rank": [20, 12], "games_played": [16, 3],
         "points_stddev": [5.0, nan], "team": ["CAR/SF", "DET"]}
    )  # fmt: skip
    card = ui.player_card("A <b>'s", "RB", "DET", 2026, weeks, seasons)
    assert "<b>" not in card and "RB, DET" in card
    assert "<dd>9.7</dd>" in card and "<dd>12</dd>" in card and "nan" not in card and "Swing" not in card
    week_chart, season_chart = card.split("<svg")[1:]
    assert week_chart.count("<rect") == 3 and week_chart.count("<polyline") == 3
    assert 'height="-' not in week_chart
    assert season_chart.count("<rect") == 2 and season_chart.count("act off") == 1
    assert ">CAR/SF</text>" in season_chart
    before = ui.player_card("A", "RB", "DET", 2025, weeks, seasons)
    assert "RB, CAR/SF (now DET)" in before and "(now" not in card
    assert "data-season='2026' data-seasons='2025,2026'" in card


def test_season_chart_always_includes_the_shown_season():
    seasons = pd.DataFrame({"season": range(2018, 2027), "points_per_game": 10.0, "team": "SF"})
    years = lambda season: [y for y in range(2018, 2027) if f">{y}<" in ui._season_chart(seasons, season)]
    assert years(2026) == years(2022) == [2022, 2023, 2024, 2025, 2026]
    assert years(2020) == [2020, 2021, 2022, 2023, 2024]
    assert years(2018)[0] == 2018


def test_player_card_without_games():
    weeks = pd.DataFrame(
        {"week": [1, 2], "actual_points": [None, None], "projected_points": [8.0, 9.0]}, dtype=float
    )
    seasons = pd.DataFrame(
        columns=["season", "points_per_game", "positional_rank", "games_played", "points_stddev"]
    )
    card = ui.player_card("Rookie", "WR", "", 2026, weeks, seasons)
    assert "No games played in 2026." in card and "<polyline" in card and "<rect" not in card


def test_comparison_marks_the_best_only_where_it_makes_sense():
    nan = float("nan")
    a = {
        "name": "A",
        "about": "RB",
        "draft": {"avg_adp": 3.0, "vorp": 5.0, "avg_rank": 4.0, "injury_rate": nan},
    }
    b = {
        "name": "B",
        "about": "WR",
        "draft": {"avg_adp": 9.0, "vorp": 2.0, "avg_rank": 2.0, "injury_rate": 0.1},
    }
    a["season"], b["season"] = (
        {"points_per_game": 20.04, "games_played": 14},
        {"points_per_game": 20.0, "games_played": 9},
    )
    table = ui.comparison([a, b], 2026, 2026).children
    rows = [r.children for r in table.children[1].children if getattr(r, "className", None) != "part"]
    body = {label.children: cells for label, *cells in rows}
    cells = lambda row: [(c.children, c.className) for c in body[row]]
    assert cells("ADP") == [("3.0", None), ("9.0", None)]
    assert cells("VORP") == [("+5.0", "best"), ("+2.0", None)]
    assert cells("Expert rank") == [("4.0", None), ("2.0", "best")]
    assert cells("Injury rate") == [("\u2013", None), ("10%", None)]  # nothing to compare with
    assert cells("Points a game") == [("20.0", None), ("20.0", None)]  # the same once rounded
    assert cells("Games") == [("14", "best"), ("9", None)]
