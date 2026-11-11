# 0020. Rest-of-season projections, starting with team ratings for future lines

- Status: Proposed
- Date: 2026-11-10

## Context
Waiver and trade decisions need a player's value over the rest of the season, and the league tool
only projects one week. Sleeper's future-week projections fill the gap in the UI mockups, but
they are not our model and cannot be tested against it. Building our own runs into four problems:

1. Most future games have no line. Kalshi lists about two weeks ahead (on 2026-11-10, games
   through 23 Nov). nflverse stores closing lines only. Our volume models start from implied points.
2. Player features cannot use games that have not happened: week 15 must use what is known now.
3. Missed games count: rest-of-season value includes the weeks a player sits.
4. Sleeper's stored projections are one week ahead only, so no blend weight can be fit for longer
   horizons.

The work is staged. This record fixes the plan and the evaluation for the whole of it, and the
method for step 1. Later steps amend it with their own method before their results are read.

## Decision
**Plan.** (1) Team ratings estimate lines for games with none. (2) Chance of playing by status and
weeks ahead, fit on 2016-2018. (3) A rest-of-season projection that reuses each player's features
as of the origin week, with each future week's line, opponent, bye and chance of playing.
(4) A rest-of-season backtest. (5) Log Sleeper's future-week projections append-only for a later
blend. (6) League tool, model card and docs.

**Step 1: team ratings (`ratings.py`).** Each team gets an offense and a defense rating, fit on the
implied points of games whose lines were known before the origin:

    implied points (T vs O) = mu + home x is_home + off_T + def_O

by weighted ridge regression. A game's weight halves every `hl` weeks, with `gap` extra weeks
between seasons; off and def shrink toward 0 with penalty `alpha`. A future game's spread is the
difference of the two teams' implied points and its total their sum. Live, Kalshi is used when it
lists the game; the ratings fill in the rest. Relocated teams keep one rating (OAK to LV, SD to
LAC, STL to LA).

**Evaluation of step 1, fixed before any result.**
- Origin: the end of week N (lines known before week N+1's first kickoff), N = 3 to 15.
  Targets: the same season's games in weeks N+1 to 17, scored against their closing lines.
- Tune `hl`, `gap`, `alpha` on 2012-2017 by MAE of implied points. Report 2019-2025.
- Baseline: each team's average implied points so far this season (spread and total follow the
  same way). Also shown: one league-average number for every team.
- Report MAE of implied points, spread and total by weeks ahead, with week-clustered bootstrap
  intervals on the gap to the baseline (`significance.py`).
- The ratings are used live at every horizon where they beat the baseline on 2019-2025; past the
  first horizon where they do not, the baseline is used.

**Evaluation of the rest-of-season projection (step 4), fixed now.** Origins weeks 4-13 of
2019-2025, each projecting every week through 16. Truth: league-scored actual points, 0 for games
missed. Primary: within-position Spearman correlation of rest-of-season totals among players with
a projection at the origin. Secondary: pairwise ordering accuracy within position, and MAE per
player-week by weeks ahead. Baselines: next week's projection x remaining games, and season-to-date
points per game.

## Why
- Lines carry what the market knows about a team (injuries, form, schedule) and are far less
  noisy than scores, so ratings fit to lines track the line a future game will close at.
- The volume models were fit on closing lines, so feeding them line estimates keeps their inputs
  on the same scale.
- Fixing metrics before results keeps 2019-2025 from being tuned on again (0019).

## Consequences
- Ratings ignore known future changes (a QB returning in week 12) until the market prices them.
- Closing lines in the test know more than a line set weeks earlier, so the test measures how well
  ratings predict where the market ends up, which is the input the volume models were fit on.
- Kalshi's two-week horizon is not testable here: nflverse has no lines set before closing. The
  recorded Kalshi snapshots (0011) can test it later.
