"""Sleeper public API (no auth). Endpoints match fantasy-football-draft-helper's
sleeper_client.py; /v1/players/nfl is cached for a day, as Sleeper asks."""

import json
import time

import pandas as pd
import requests

from nfl_model import config

BASE = "https://api.sleeper.app"
_SESSION = requests.Session()

# Sleeper team code -> nflverse team code, where they differ
TEAM_TO_NFLVERSE = {"LAR": "LA"}


def _get(path: str, params: dict | None = None, retries: int = 4) -> object:
    for attempt in range(retries):
        try:
            resp = _SESSION.get(f"{BASE}{path}", params=params, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(2**attempt)
    raise RuntimeError("unreachable")


def state() -> dict:
    """Current season and week, e.g. {"season": "2026", "week": 7, ...}."""
    return _get("/v1/state/nfl")


def players() -> dict:
    """Every NFL player Sleeper knows, keyed by Sleeper ID. Cached a day in data/cache/."""
    path = config.CACHE_DIR / "sleeper_players.json"
    if path.exists() and time.time() - path.stat().st_mtime < 24 * 3600:
        return json.loads(path.read_text())
    data = _get("/v1/players/nfl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return data


def players_frame() -> pd.DataFrame:
    """One row per Sleeper player: name, position, team (nflverse code), injury status, gsis_id."""
    rows = []
    for pid, p in players().items():
        if not p:
            continue
        rows.append(
            {
                "sleeper_id": pid,
                "name": p.get("full_name")
                or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
                or pid,
                "position": p.get("position"),
                "sleeper_team": p.get("team"),
                "team": TEAM_TO_NFLVERSE.get(p.get("team"), p.get("team")),
                "injury_status": p.get("injury_status"),
                "status": p.get("status"),
                "gsis_id": (p.get("gsis_id") or "").strip() or None,
            }
        )
    return pd.DataFrame(rows)


def league(league_id: str) -> dict:
    """League settings: name, season, scoring_settings, roster_positions."""
    return _get(f"/v1/league/{league_id}")


def rosters(league_id: str) -> list[dict]:
    """One entry per roster: roster_id, owner_id, players."""
    return _get(f"/v1/league/{league_id}/rosters")


def users(league_id: str) -> list[dict]:
    """One entry per league member: user_id, display_name."""
    return _get(f"/v1/league/{league_id}/users")


def matchups(league_id: str, week: int) -> list[dict]:
    """One entry per roster: roster_id, matchup_id, starters (player IDs, "0" for empty)."""
    return _get(f"/v1/league/{league_id}/matchups/{week}")


def drafts(league_id: str) -> list[dict]:
    """The league's drafts: draft_id, status, season, type."""
    return _get(f"/v1/league/{league_id}/drafts")


def draft(draft_id: str) -> dict:
    """One draft: type, status, season, settings (teams, rounds), draft_order, slot_to_roster_id."""
    return _get(f"/v1/draft/{draft_id}")


def traded_picks(draft_id: str) -> list[dict]:
    """Traded picks of a draft: round, roster_id (whose pick it was), owner_id (whose it is now)."""
    return _get(f"/v1/draft/{draft_id}/traded_picks")


def draft_picks(draft_id: str) -> list[dict]:
    """Picks made so far: pick_no, round, roster_id, picked_by (user_id), player_id, is_keeper, metadata."""
    return _get(f"/v1/draft/{draft_id}/picks")


def transactions(league_id: str, week: int) -> list[dict]:
    """Trades, waivers and free agent moves: status, adds (player_id -> roster_id). Week 0 is preseason."""
    return _get(f"/v1/league/{league_id}/transactions/{week}")


def projections(season: int, week: int) -> list[dict]:
    """Sleeper's regular-season projections for one week: player_id and projected stats."""
    return _get(f"/projections/nfl/{season}/{week}", params={"season_type": "regular"})


def trending_adds(hours: int = 24, limit: int = 200) -> dict[str, int]:
    """Adds per Sleeper player ID over the last `hours`, for the most-added `limit` players."""
    rows = _get("/v1/players/nfl/trending/add", params={"lookback_hours": hours, "limit": limit})
    return {r["player_id"]: r["count"] for r in rows}


def score_projection(stats: dict, scoring: dict[str, float]) -> float:
    """Sleeper projection stats are keyed like scoring_settings, so scoring is a dot product."""
    return float(sum(v * scoring.get(k, 0.0) for k, v in stats.items() if isinstance(v, (int, float))))
