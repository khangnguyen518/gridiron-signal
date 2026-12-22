"""The start/sit page: one self-contained HTML file built from a league run's output folder.

`nflm league` calls `build` after every run. It reads the run's CSVs and `matchup.json`, fills the
template `start_sit.html`, and writes the page into the run folder and to output/ui/start_sit.html,
which always holds the latest run. Both are gitignored: they hold the league's data.
"""

import json
from pathlib import Path

import pandas as pd

from nfl_model import config

TEMPLATE = Path(__file__).with_name("start_sit.html")
PLACEHOLDER = "/*DATA*/null"
# CSV column -> the short name the page's script uses
COLS = {
    "slot": "slot",
    "name": "name",
    "position": "pos",
    "sleeper_team": "team",
    "opponent": "opp",
    "proj": "proj",
    "p10": "p10",
    "p90": "p90",
    "ours": "ours",
    "sleeper": "sleeper",
    "implied_points": "implied",
    "flag": "flag",
    "q_play": "q",
    "kickoff_utc": "ko",
    "state": "state",
    "upgrade": "up",
    "adds_24h": "adds",
}


def _records(path: Path, kickoffs: dict[str, str]) -> list[dict]:
    """A player CSV as page rows. Kickers and defenses carry no kickoff, so they take their team's."""
    df = pd.read_csv(path)
    if df.empty:
        return []
    df["kickoff_utc"] = df["kickoff_utc"].astype("object").fillna(df["sleeper_team"].map(kickoffs))
    df["kickoff_utc"] = pd.to_datetime(df["kickoff_utc"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df = df[[c for c in COLS if c in df]].rename(columns=COLS)
    return json.loads(df.to_json(orient="records"))


def _calls(path: Path) -> list[dict]:
    """The close calls, or none: a run without any writes a file with no columns."""
    try:
        return json.loads(pd.read_csv(path).to_json(orient="records"))
    except pd.errors.EmptyDataError:
        return []


def page_data(folder: Path) -> dict:
    """Everything the page shows, from one run folder."""
    everyone = pd.read_csv(folder / "all_projections.csv", usecols=["sleeper_team", "kickoff_utc"])
    by_team = everyone.dropna().drop_duplicates("sleeper_team").set_index("sleeper_team")
    kickoffs = by_team["kickoff_utc"].to_dict()
    return {
        **json.loads((folder / "matchup.json").read_text()),
        **{k: _records(folder / f"{k}.csv", kickoffs) for k in ("lineup", "bench", "waivers")},
        "calls": _calls(folder / "close_calls.csv"),
    }


def build(folder: Path) -> Path:
    """Write the page for a run folder, and copy it to output/ui/start_sit.html. Returns the copy."""
    # "<" escaped so no name can close the script tag
    blob = json.dumps(page_data(folder)).replace("<", "\\u003c")
    page = TEMPLATE.read_text(encoding="utf-8").replace(PLACEHOLDER, blob)
    latest = config.OUTPUT_DIR / "ui" / "start_sit.html"
    latest.parent.mkdir(parents=True, exist_ok=True)
    for path in (folder / "start_sit.html", latest):
        path.write_text(page, encoding="utf-8")
    return latest
