# Model

How a projection is computed, with the code location of each step.

## Overview

```
team implied points  = (total + spread) / 2
team volume (4 fits) = f(implied points, spread, team's recent volume)       model.py
player usage         = team volume x player's recent share                   features.py
                       x availability scale (who else plays this week)       availability.py
                       pulled toward his team's share for his role (WR1...)  roles.py
player stat line     = usage x efficiency shrunk to the position average
player TDs           = team TDs x red-zone share
points               = league scoring on the stat line                       scoring.py
blend                = w x ours + (1 - w) x Sleeper + shift + matchup          backtest.py, matchup.py
```

Two projections are built. **Points share** is a one-line baseline. **Opportunity** is the
real model. Each is also blended with Sleeper.

## Recency weighting (`features.lagged_wsum`)

Every player and team feature is an exponentially weighted sum over earlier games only:

```
S_g = sum over earlier games i of  lambda^(g - 1 - i) * x_i,   lambda = 0.5^(1 / half_life)
```

The previous game has weight 1, the game `half_life` games back has weight 0.5. Weights count
games played, not calendar weeks, and carry across seasons. It is vectorized as
`lambda^i * cumsum(x * lambda^-i)` per group, which stays finite for 300+ game careers.

**No leakage:** the current game's value is subtracted out, so changing a game's stats never
changes that game's features (`tests/test_features.py`).

## Usage shares (half-life `hl_share`)

| Feature | Formula |
|---|---|
| `target_share` | S(targets) / S(team pass attempts) |
| `carry_share` | S(carries) / S(team rush attempts) |
| `att_share` | S(pass attempts) / S(team pass attempts), about 1 for a starting QB |
| `rz_target_share` | (S(rz targets) + k_rz x target_share) / (S(team rz pass attempts) + k_rz) |
| `rz_carry_share` | (S(rz carries) + k_rz x carry_share) / (S(team rz rush attempts) + k_rz) |
| `points_share` | S(fantasy points) / S(team points) |

Shares are ratios of weighted sums, not averages of weekly ratios, so a 2-target week in a
20-attempt game counts less than a 2-target week in a 50-attempt game. Team totals come from
the player's own games, so a share is always relative to the team he played for.

## Availability renormalization (`availability.py`)

A recent share says nothing about who else plays this week. Each team-game's shares are
rescaled so the players **expected to play** add up to what the team usually spreads.

| Share | Group | S (now) | Usual |
|---|---|---|---|
| targets | RB, WR, TE separately | sum of shares of players at that position expected to play | team's recent share of targets to that position x stale-share factor |
| carries | RB | same | same, for carries |
| pass attempts | QBs | top attempt share among QBs expected to play | a usual starter's share (0.988) |

```
scale = clip((usual / S) ^ beta)       targets, carries: clip 0.5-2;  attempts: 0.5-40
```

- **Team's own usual.** `add_team_usual` takes, for each team and position group, the
  recency-weighted fraction of team targets (carries) that went to that group in earlier games
  (half-life `hl_team`). A team that throws to its TEs keeps doing so; nobody is pushed toward
  the league average. An earlier version used league medians and, for example, gave a pocket QB
  1.74x carries because his team rarely runs its QB.
- **Stale-share factor.** S runs higher than the true fraction because shares come from each
  player's own games (a returning WR still carries his old share). The factor is the median of
  S / usual over 2016-2018: WR 1.09, RB 1.12, TE 1.14 for targets; RB 1.08 for carries.
- **Within the position group.** A missing WR's targets go to the other WRs. Spreading them
  over all positions tuned worse (MAE 4.604 vs 4.596 on 2016-2018).
- **QBs use the top share, not a sum.** Backups keep big shares from old spot starts, so a sum
  is misleading. With the top share, a backup with 4% of attempts becomes the starter when the
  starter is out. QB carries are not adjusted: a backup does not inherit the starter's rushing.
- **No double counting.** A player out for a few games is already absorbed by his teammates'
  recent shares, so S is near usual and the scale is near 1. Returning starters push S above
  usual and scale teammates down.
- **Red-zone shares** scale with their base share.
- **Expected to play.** Backtest: from nflverse roster status and the injury report known before
  kickoff (`int_player_game_status`), in two versions:
  - `lock`: on the game-day active list and not Out (what you know after inactives post).
  - `midweek`: on the roster and not Out or Doubtful (what the injury report alone says).
  Live: Sleeper's injury status, with Out, IR, PUP, Sus, NA, DNR and Doubtful as not playing,
  which matches `midweek`. The live model uses the midweek settings.
- **Placeholder rows.** A rostered player who did not play gets a row with `played = 0`, so his
  share counts in S. `lagged_wsum`'s `step` keeps such rows from adding to or aging his history.

## Questionable players (`questionable.py`, decision 0017)

A Questionable player's projection is multiplied by his chance to play times his production when
playing, by his last practice before the game (from the nflverse injury report):

| Last practice | Chance to play | Production if playing | Multiplier |
|---|---|---|---|
| Did not participate | 0.445 | 0.84 | 0.37 |
| Limited | 0.727 | 0.93 | 0.68 |
| Full | 0.873 | 0.94 | 0.82 |
| No practice status | 0.710 | 0.92 | 0.66 |

Fit on 2016-2018 regulars (players who played their team's previous game): chance to play is the
share who played; production is (actual / our projection) among those who played, divided by the
same ratio for healthy regulars. It is applied after the blend. In simulated games a Questionable
player scores 0 in a 1 - chance share of games and is otherwise centered on his projection times
the production factor, so ranges and win probability carry the risk that he sits.

Teammates do not yet absorb his expected missing share: renormalization counts him as playing.

## Roles and team role curves (`roles.py`, decision 0014)

After availability renormalization, each week:

1. **Role.** A team's expected-to-play WRs, TEs and RBs are ranked within position by pregame depth
   chart tier (1 = starter; `int_player_game_depth`), then by recent share (target share for WRs and
   TEs, carry share for RBs). Rank 1 is the WR1, RB1 or TE1. Players not on the chart rank last.
2. **Role curve.** For each team and role, the share that role actually got in the team's earlier
   games, recency-weighted (half-life 8 team games): `curve_target` and `curve_carry`. This is how
   the offense spreads the ball. A WR1 curve of 0.30 means the scheme feeds its top receiver; 0.18
   means it spreads targets. An RB1 carry curve of 0.70 is a workhorse backfield; 0.40 a committee.
3. **Pull.** `share' = (n x share + 2 x curve) / (n + 2)` for target shares (WR, TE, RB) and carry
   shares (RB), where n is the player's recency-weighted games (`share_games`). Red-zone shares
   scale with their base share.

A player with a long, steady role barely moves; a new starter, a returning player or a rookie
leans on what the role usually gets on that team. Ranking by depth chart first beat ranking by
recent share alone, so a player just named a starter takes the starter's curve.

## Efficiency (half-life `hl_eff`, shrinkage `k`)

```
rate = (S(numerator) + k x prior) / (S(denominator) + k)
```

| Rate | Numerator / denominator | Base k |
|---|---|---|
| `catch_rate` | receptions / targets | 40 |
| `yds_per_target` | receiving yards / targets | 40 |
| `yds_per_carry` | rushing yards / carries | 60 |
| `yds_per_att` | passing yards / pass attempts | 150 |
| `int_rate` | interceptions / pass attempts | 150 |

Every k is multiplied by `k_mult`. Priors (`features.season_priors`) are position rates over
all seasons **before** the projected season. Passing priors come from QBs for every position.
Fumbles use the position prior rate only (per target plus carry).

## Team volume (`model.fit_volume_models`)

One linear regression per team stat, fit on played team-games from seasons before the projected one:

| Target | Inputs |
|---|---|
| pass attempts | implied points, spread, team's recent pass attempts |
| rush attempts | implied points, spread, team's recent rush attempts, **team's neutral-situation pass rate, plays per game, opponent defense's neutral pass rate faced** |
| pass TDs | implied points x team's recent pass share of TDs |
| rush TDs | implied points x (1 - that share), **implied points x each red-zone rate: team TD rate per trip, opponent defense's TD rate allowed, team and opponent-defense pass share of red-zone TDs, team red-zone pass rate** |

Inputs in bold were added on 2026-10-23 (decision 0013) and chosen per target on 2013-2018: the
same inputs made passing projections worse for WRs and TEs, so passing keeps the original inputs.

**Team play calling and red zone** (`features.add_team_features`, from `int_team_game_situations`):
recency-weighted with `hl_team`. Neutral situations are 1st and 2nd down in quarters 1-3 with the
score within 7, where pass rate reflects the play caller rather than the scoreboard. Each team row
also carries the opponent's defensive rates (`opp_def_*`). Under a new head coach, the play-calling
rates are shrunk toward the team's full history with a pseudo-count of 2 games (`coach_k`), so his
own games take over quickly; this barely mattered in testing.

"Recent" is a weighted per-game average with half-life `hl_team`. The spread carries game
script: favorites run more, underdogs throw more. Predictions are clipped at 0.

## Opportunity projection (`model.project`)

```
targets      = team pass attempts x target_share
receptions   = targets x catch_rate
rec yards    = targets x yds_per_target
rec TDs      = team pass TDs x rz_target_share
carries      = team rush attempts x carry_share
rush yards   = carries x yds_per_carry
rush TDs     = team rush TDs x rz_carry_share
pass att     = team pass attempts x att_share
pass yards   = pass att x yds_per_att
pass TDs     = team pass TDs x att_share
INTs         = pass att x int_rate
fumbles lost = (targets + carries) x position fumble rate
```

Points come from `scoring.fantasy_points` with the league's `scoring_settings`. Two-point
conversions and yardage bonuses are not projected.

**Points share** baseline: `implied points x points_share`, with its own tuned half-life.

## Blend

```
blend = w x opportunity + (1 - w) x Sleeper + shift + matchup
```

`w` is picked per position on a 0.05 grid to minimize MAE on earlier seasons. Then `shift` is the
median of (actual - blend) at that `w` on the same seasons: the constant that minimizes MAE.
Fantasy points are right-skewed, so the median sits below the mean and the shift is negative
(decision 0016). Picking `w` first means one constant per position never reorders players within
it. Live values come from all seasons 2018-2025 with availability renormalization (`model_card.json`):

| Position | w on our model | shift (points) |
|---|---|---|
| QB | 0.60 | -0.60 |
| TE | 0.45 | -0.46 |
| WR | 0.45 | -0.84 |
| RB | 0.20 | -0.73 |

When only one projection exists (a rookie with no NFL game, a K or DEF), that one is used, unshifted.

**Matchup** (`matchup.py`, decision 0018): weight x the opponent's points allowed to the player's
position. For every player-game, his fantasy points minus his own prior average (half-life 6 games)
is how much better or worse he did than usual; a defense's points allowed to a position is the
recency-weighted mean of that over the opposing players at it in its earlier games (half-life 8,
shrunk with 4 pseudo-players of 0). Measuring against each opposing player's own average keeps a
defense from being credited for the offenses it happened to face. The weight is a median
regression of the blend's misses on this signal without an intercept (so the shift's level is
untouched): 0.158 live, from 2019-2025. Typical size 0.14 points; a defense that allowed 3 points
over expectation to TEs adds about half a point to a TE facing it. Efficiency allowed and passing
volume allowed were tested too and added nothing (`docs/backtest.md`).

## Tuned parameters (current model card)

| Parameter | Value | Grid searched |
|---|---|---|
| `hl_share` | 2 games | 1, 1.5, 2, 3, 4, 6, 8, 12 |
| `hl_eff` | 3 games | 1, 2, 3, 4, 6, 8, 16, 32 |
| `k_mult` | 0.5 | 0.125, 0.25, 0.5, 1, 2 |
| `hl_team` | 8 games | 2, 4, 8, 16, 32 |
| points-share half-life | 8 games | same as `hl_share` |
| `beta_target` (midweek) | 0.5 | 0, 0.25, 0.5, 0.75, 1 |
| `beta_carry` (midweek) | 0.75 | same |
| `beta_att` (midweek) | 0.75 | same |
| role curve half-life | 8 team games | 4, 8, 16 |
| role pull, targets and carries | 2 games each | 0, 0.5, 1, 2, 4, 8, 16 |

The betas were tuned on 2016-2018 (roster status is complete from 2016). The `lock` version
tuned to 0.5, 0.5, 0.75.

See `docs/backtest.md` for how they were chosen and how much each matters.

## Kickers and team defenses (`kdef.py`, decision 0021)

Each team-game gets a stat line for its defense and its kicker slot, scored with the league's
settings, then blended with Sleeper and shifted like the skill positions (0016):

| Unit | Stat | Model |
|---|---|---|
| Defense | points allowed (Sleeper's: minus the opponent's defensive and special-teams TDs) | opponent implied points + a residual drawn from earlier seasons' misses; the bracket points are averaged over that distribution |
| Defense | sacks, INTs, fumble recoveries, forced fumbles, def/ST TDs, safeties, blocked kicks, ST fumble recoveries | Poisson regression on opponent implied points, own spread, the defense's recent rate and the opponent offense's recent rate allowed (half-life 8 games, shrunk toward the league average of earlier games) |
| Kicker | field goal attempts by distance band (0-19, 20-29, 30-39, 40-49, 50+), extra point attempts | Poisson regression on own implied points and spread |
| Kicker | makes | league make rate per band from earlier seasons: 0.97 (20-29) down to 0.65 (50+); XP 0.96 |

Fit on every season with lines before the projected one (2010 onward). Live: blend weight on ours
0.40 for defenses and 0.90 for kickers, shifts -1.12 and -0.31. A team's kicker slot goes to its
kicker with the highest Sleeper projection. Ranges are the model's own draws, stretched by a factor
calibrated on 2015-2017 (defense 1.25, kicker 0.9), centered on the blend before its shift.

## Game simulation and ranges (`simulate.py`)

Every live player gets 10,000 simulated games, one NFL game at a time (decision 0023). The simulation plays each NFL game once per
draw, so teammates and opponents share the same game:

| Step | Draw |
|---|---|
| Game | home margin ~ Normal(spread, 13.2), total ~ Normal(total, 13.4) (spreads measured on 2012-2017; their correlation, 0.05, is ignored) |
| Team | points = (total +/- margin) / 2; scoring factor F = points / implied points |
| Script | pass attempts x exp(-0.040 x margin deviation / 7), rush attempts x exp(+0.088 x ...): a team that falls behind throws more and runs less (fit on 2012-2017) |
| Usage | Dirichlet split of team targets and carries around each player's share (concentration kappa = 30), then Poisson counts. A pseudo-player per team holds the usage no listed player has. |
| Efficiency | catches ~ Binomial(targets, catch rate); yards = n x mean x F^0.5 + sqrt(n) x sd x Normal, with sd 10.3 yards per catch and 6.3 per carry (measured on 2012-2017 play-by-play) |
| Touchdowns | receiving and rushing TDs ~ Poisson(team TDs x F x red-zone share) |
| QB | passing yards and TDs are his attempt share of the team's receiving yards and TDs, so a QB and his receivers rise and fall together |
| Points | the league's scoring on every simulated stat line |

Then, per player:
1. **Center** the draws on the projection in use by scaling. Live, that is the blend before its
   median shift: scaling sets each player's mean, and the shifted blend is a median (decision 0016).
2. **Stretch tails** per position (downside, upside): QB 1.1, 0.9; RB 1.0, 1.1; WR 1.0, 1.1; TE 1.0, 1.1.
3. **Mix with history.** A draw at percentile u becomes w x draw + (1 - w) x (projection + the
   historical miss at percentile u for that position and projection quintile). Weights on the
   simulation: QB 0.25, RB 0.75, WR 0.75, TE 0.5. QB ranges lean on history, which beats the
   simulation for QBs. The historical misses (99 percentiles x 4 positions x 5 projection
   levels) are stored in the model card.

Steps 2 and 3 only reshape each player's own range; his rank in every simulated game stays the
same, so the correlations between players carry over. The range shown is the 10th to 90th
percentile: 80% of outcomes should land inside it.

Players with no simulation: skill players with no NFL game yet use the historical misses alone;
kickers and defenses use their own model's draws (above, decision 0021); Normal(projection, 4.0 or
5.5) only for a kicker or defense the model does not cover.

**Win probability:** your starters' simulated totals against your opponent's (their set
starters, else their best-projection lineup), from the same draws, ties counted as half. The
lineup search then swaps a bench player into a starter's slot while win probability rises by
at least 1 point (decision 0023); with shared draws, the comparison between two lineups is far less noisy
than either number alone.

## Team ratings for future lines (`ratings.py`, decision 0020)

The first step toward rest-of-season projections. Kalshi lists about two weeks ahead and nflverse
stores closing lines only, so later games need a line estimate. Each team gets an offense and a
defense rating, fit on the implied points of games whose lines are known:

```
implied points (T vs O) = mu + home x is_home + off_T + def_O
spread = T's implied - O's implied,  total = their sum
```

Weighted ridge regression: a game's weight halves every 1.5 weeks (`hl`), with 2 extra weeks
between seasons (`gap`), and off and def shrink toward 0 with penalty 0.1 (`alpha`), tuned on
2012-2017 (`model_card.json` under `ratings`). Relocated teams keep one rating. Results by weeks
ahead are in `docs/backtest.md`. Not used by live projections yet.

## Not modeled yet
- Teammates of a Questionable player: renormalization still counts him as fully playing.
- Who absorbs vacated usage beyond "same position group, in proportion to current shares"
  (for example, the WR2 moving into the WR1's role specifically).
- Rookies or new signings with no NFL game absorb usage in reality but are not in S.
- Correlation between kickers or defenses and the rest of the game (they are drawn independently).
- Weather and home field beyond what the lines already price in. The opposing defense enters through the lines, its play-calling and red-zone rates, and points allowed by position (0018), not through efficiency allowed.
