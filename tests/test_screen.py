import json

import numpy as np
import pandas as pd
import pytest

from nfl_model import config, screen
from nfl_model.league import matchup_summary

KICKOFF = "2026-12-27 18:00:00+00:00"


def player(name, position, team, kickoff=KICKOFF, **extra):
    row = {"name": name, "position": position, "sleeper_team": team, "opponent": "ATL", "proj": 10.0}
    return {**row, "p10": 3.0, "p90": 20.0, "flag": None, "kickoff_utc": kickoff, **extra}


@pytest.fixture
def run_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    folder = tmp_path / "run"
    folder.mkdir()
    qb, kicker = player("A Passer", "QB", "TB"), player("A Kicker", "K", "TB", kickoff=None)
    lineup = pd.DataFrame([{"slot": "QB", **qb}, {"slot": "K", **kicker}, {"slot": "TE"}])
    lineup.to_csv(folder / "lineup.csv", index=False)
    pd.DataFrame([player("</script><b>x", "WR", "NO")]).to_csv(folder / "bench.csv", index=False)
    pd.DataFrame([player("A Free Agent", "QB", "LV", upgrade=5.3)]).to_csv(
        folder / "waivers.csv", index=False
    )
    pd.DataFrame([qb, kicker]).to_csv(folder / "all_projections.csv", index=False)
    pd.DataFrame().to_csv(folder / "close_calls.csv", index=False)  # a run with no close calls
    info = {"week": 16, "built": "2026-12-22T08:25:00+00:00", "notes": [], "matchup": None}
    (folder / "matchup.json").write_text(json.dumps(info))
    return folder


def test_page_data_fills_kicker_kickoff_and_allows_empty_slots_and_calls(run_folder):
    data = screen.page_data(run_folder)
    qb, kicker, empty = data["lineup"]
    assert qb["ko"] == kicker["ko"] == "2026-12-27T18:00:00Z"
    assert empty["name"] is None
    assert empty["ko"] is None
    assert data["calls"] == []
    assert data["waivers"][0]["up"] == 5.3


def test_build_writes_both_pages_with_names_escaped(run_folder):
    latest = screen.build(run_folder)
    page = latest.read_text(encoding="utf-8")
    assert latest == config.OUTPUT_DIR / "ui" / "start_sit.html"
    assert page == (run_folder / "start_sit.html").read_text(encoding="utf-8")
    assert screen.PLACEHOLDER not in page
    assert "</script><b>x" not in page
    assert "\\u003c/script>\\u003cb>x" in page


def test_template_has_one_placeholder():
    assert screen.TEMPLATE.read_text(encoding="utf-8").count(screen.PLACEHOLDER) == 1


def test_matchup_summary_matches_the_printed_rounding():
    mine, theirs = np.arange(101.0), np.arange(101.0) + 10
    out = matchup_summary("rival", 0.585, mine, theirs)
    assert out["win"] == int(f"{0.585:.0%}".rstrip("%"))
    assert out["you"] == {"p10": 10, "p50": 50, "p90": 90}
    assert out["them"] == {"p10": 20, "p50": 60, "p90": 100}
