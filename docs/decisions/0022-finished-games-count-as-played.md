# 0022. Finished games count at their real score, and started players are locked

- Status: Accepted
- Date: 2026-12-22
- Extends: 0012, 0016

## Context
Once a game's stats loaded, `nflm league` had no projection of its own for that game's players and
fell back to Sleeper's. The lineup, win probability and swaps then treated a finished game as still to
be played. On 2026-11-29 the suggested lineup held three players at projections for games already
over. Daily runs (0010) make this common: every Saturday to Monday post has finished games.

## Decision
After the projections are built, `league.apply_results` applies what has happened:
- A player is locked once his team's kickoff has passed.
- A finished game (stats loaded, or 3.5 hours after kickoff) counts at Sleeper's league-scored points,
  the same in every simulated game.
- A running game counts at the points so far plus the unplayed share of the projection, by time since
  kickoff over 3.5 hours.
- Locked starters keep the slots set in Sleeper. Locked bench players cannot be started. Swaps, close
  calls and waiver targets use only players still to play. This holds for the opponent too.
- It runs in `league.run` only. The forward-test log (0019) is unchanged.

## Why
- Sleeper publishes the points and the started slots, already scored with the league's settings, so
  nothing has to be rebuilt from play-by-play, which arrives a day later.
- Win probability on Monday is mostly decided by points already scored.

## Consequences
- The running-game rule is a simple pace assumption and has not been backtested.
- A game delayed past 3.5 hours counts as final early, at the points so far. The next run corrects it.
