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
