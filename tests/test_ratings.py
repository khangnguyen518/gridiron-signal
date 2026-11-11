import numpy as np
import pandas as pd

from nfl_model import ratings
from nfl_model.ratings import RatingParams

OFF = {"A": 3.0, "B": 0.0, "C": -1.0, "D": -2.0}
DEF = {"A": -2.0, "B": 1.0, "C": 0.0, "D": 1.0}
MU, HOME = 22.0, 1.0


def games(seasons=(2020,), weeks=range(1, 13)) -> pd.DataFrame:
    """Round robin of four teams, lines set exactly by known ratings."""
    pairs = [("A", "B"), ("C", "D"), ("A", "C"), ("B", "D"), ("A", "D"), ("B", "C")]
    rows = []
    for season in seasons:
        for week in weeks:
            kick = pd.Timestamp(f"{season}-09-01", tz="UTC") + pd.Timedelta(weeks=week)
            for i, (home, away) in enumerate(pairs[(week % 3) * 2 : (week % 3) * 2 + 2]):
                gid = f"{season}_{week:02d}_{i}"
                hi = MU + HOME + OFF[home] + DEF[away]
                ai = MU + OFF[away] + DEF[home]
                for team, opp, is_home, imp, opp_imp in (
                    (home, away, True, hi, ai),
                    (away, home, False, ai, hi),
                ):
                    rows.append(
                        {
                            "game_id": gid,
                            "season": season,
                            "week": week,
                            "kickoff_utc": kick,
                            "lines_known_at": kick - pd.Timedelta(minutes=5),
                            "team": team,
                            "opponent": opp,
                            "is_home": is_home,
                            "spread": imp - opp_imp,
                            "total_line": imp + opp_imp,
                            "implied_points": imp,
                        }
                    )
    return pd.DataFrame(rows)


def test_fit_recovers_known_ratings():
    rows = ratings.prepare(games())
    r = ratings.fit(rows, 2020, 13, RatingParams(hl=100, gap=0, alpha=1e-6))
    assert abs(r.home - HOME) < 1e-3
    # off and def are identified up to a constant shared with mu: compare predicted lines instead
    pred = ratings.predict(r, rows)
    assert np.allclose(pred["implied_points"], rows["implied_points"], atol=1e-3)


def test_predict_spread_and_total_match_implied_points():
    rows = ratings.prepare(games())
    r = ratings.fit(rows, 2020, 13, RatingParams(hl=4, gap=0, alpha=3))
    pred = ratings.predict(r, rows)
    home, away = pred[rows["is_home"]].reset_index(drop=True), pred[~rows["is_home"]].reset_index(drop=True)
    assert np.allclose(home["spread"], -away["spread"])
    assert np.allclose(home["total_line"], away["total_line"])
    assert np.allclose(home["implied_points"] + away["implied_points"], home["total_line"])


def test_shrinkage_pulls_ratings_toward_average():
    rows = ratings.prepare(games())
    loose = ratings.fit(rows, 2020, 13, RatingParams(hl=100, gap=0, alpha=0.01))
    tight = ratings.fit(rows, 2020, 13, RatingParams(hl=100, gap=0, alpha=1e4))
    assert max(abs(v) for v in tight.off.values()) < 0.1 * max(abs(v) for v in loose.off.values())


def test_folds_train_only_on_lines_known_before_the_origin():
    rows = ratings.prepare(games(seasons=(2019, 2020), weeks=range(1, 18)))
    for f in ratings.origins(rows, range(2020, 2021)):
        before = rows[(rows["season"] == 2020) & (rows["week"] == f["origin"] + 1)]["kickoff_utc"].min()
        assert (f["train"]["known_at"] < before).all()
        assert (f["target"]["week"] > f["origin"]).all()
        assert (f["current"]["season"] == 2020).all() and (f["current"]["week"] <= f["origin"]).all()


def test_relocated_teams_share_a_rating():
    tg = games().replace({"team": {"D": "OAK"}, "opponent": {"D": "OAK"}})
    rows = ratings.prepare(tg)
    assert "OAK" not in set(rows["team"]) and "LV" in set(rows["team"])


def test_season_average_falls_back_to_league_average():
    rows = ratings.prepare(games())
    current = rows[rows["team"] != "D"]
    base = ratings.season_average(current, rows[rows["team"] == "D"])
    assert np.allclose(base["implied_points"], current["implied_points"].mean())


def test_use_through_stops_at_first_horizon_that_does_not_beat_the_baseline():
    table = pd.DataFrame(
        {
            "weeks_ahead": ["1", "2", "3", "4", "1-14"],
            "lo": [1, 2, 3, 4, 1],
            "hi": [1, 2, 3, 4, 14],
            "gap_hi": [-0.2, -0.1, 0.05, -0.1, -0.1],
        }
    )
    assert ratings.use_through(table) == 2
