"""Thin wrapper around the Sleeper public API (no auth required).

Endpoints used:
  - /v1/players/nfl                              -- full player dimension (~14MB)
  - /v1/league/{league_id}                        -- league settings + scoring_settings
  - /v1/league/{league_id}/rosters                -- roster ownership
  - /v1/league/{league_id}/users                  -- league members
  - /v1/league/{league_id}/drafts                 -- this league's draft(s) (draft_id, status)
  - /v1/draft/{draft_id}/picks                    -- picks made so far in a live/completed draft
  - /stats/nfl/{season}/{week}?season_type=...    -- actual weekly stats
  - /projections/nfl/{season}/{week}?season_type=... -- weekly projections

None of this is officially documented by Sleeper; endpoints and field names were
confirmed by hitting them directly during planning.
"""

import time

import requests

BASE = "https://api.sleeper.app"
_SESSION = requests.Session()


def _get(path: str, params: dict | None = None, retries: int = 3) -> object:
    url = f"{BASE}{path}"
    last_exc = None
    for attempt in range(retries):
        try:
            resp = _SESSION.get(url, params=params, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            last_exc = e
            print(f"[sleeper_client] {url} attempt {attempt + 1} failed: {e}")
            time.sleep(2 ** attempt)
    raise last_exc


def get_players() -> dict:
    """~12k entries keyed by player_id. Sleeper asks this be called at most
    once/day -- callers should cache the result, not loop it."""
    return _get("/v1/players/nfl")


def get_league(league_id: str) -> dict:
    return _get(f"/v1/league/{league_id}")


def get_rosters(league_id: str) -> list:
    return _get(f"/v1/league/{league_id}/rosters")


def get_users(league_id: str) -> list:
    return _get(f"/v1/league/{league_id}/users")


def get_league_drafts(league_id: str) -> list:
    return _get(f"/v1/league/{league_id}/drafts")


def get_draft_picks(draft_id: str) -> list:
    """Empty list before the draft starts; grows in real time as picks are
    made. Each pick has player_id (matches our player_id space directly --
    no name-matching needed, unlike the 3rd-party ADP sources), pick_no,
    round, roster_id, and picked_by (Sleeper user_id)."""
    return _get(f"/v1/draft/{draft_id}/picks")


def get_weekly_stats(season: int, week: int, season_type: str = "regular") -> list:
    return _get(f"/stats/nfl/{season}/{week}", params={"season_type": season_type})


def get_weekly_projections(season: int, week: int, season_type: str = "regular") -> list:
    return _get(f"/projections/nfl/{season}/{week}", params={"season_type": season_type})
