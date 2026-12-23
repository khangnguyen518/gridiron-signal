# AGENTS.md

## Project
Weekly NFL fantasy projections built top-down from betting lines and player usage,
blended with Sleeper's projections, plus a Sleeper league tool for start/sit and waivers.
Audience: the owner, for personal fantasy decisions and as a portfolio project.

Read `docs/architecture.md` before changing structure and `docs/model.md` before changing
features or the projection math. Each rule below links to a record in `docs/decisions/`.
A change that breaks a decision needs a new record first.

## Stack
- Python 3.12 (`.python-version`), managed with uv. `uv.lock` is committed.
- Warehouse: BigQuery. This repo writes only to `NFLM_GCP_PROJECT.NFLM_DATASET` (default `gen-lang-client-0525946386.nflm_dev`), apart from the recorders (`nflm_raw`) and `draft/` (`ff_raw`, `ff_marts`).
- Transform: dbt Core with dbt-bigquery, in `dbt/`. Features and models: pandas and scikit-learn, in `src/nfl_model/`. (0003)
- Auth: Application Default Credentials. No key files, except `draft/`, whose `.env` points to a service account key outside the repo.
- Lint: ruff. Test: pytest.

## Sources (0001, 0002, 0024)
- **sports_db** (`~/projects/sports_db`): nflverse staging in `SPORTS_DB_STAGING` (default `dev_staging`), plus `raw_nfl.rosters_weekly` for Sleeper IDs only. Read only.
- **Draft helper** (`draft/`): Sleeper weekly projections and league-scored actuals in `ff_marts`. Read only outside `draft/`. (0024)
- **Sleeper public API**: league, rosters, users, projections, players (cached a day), trending adds.
- **Kalshi public API**: NFL spread, total and winner markets, recorded hourly into `nflm_raw` and read live; player props, recorded hourly (0015). Kept here, never loaded into sports_db.

## Repo map
- `dbt/models/intermediate/` team games with lines, team play calling, player games, availability,
  depth chart tiers, Sleeper crosswalk, recorded Kalshi lines matched to games
- `dbt/models/marts/`        `fct_player_game_inputs` (the model input table), `fct_kalshi_closing_lines`
- `src/nfl_model/cli.py`     the `nflm` command and its subcommands
- `src/nfl_model/config.py`  settings from `.env`, read by every module
- `src/nfl_model/data.py`    BigQuery reads cached as Parquet in `data/cache/`
- `src/nfl_model/features.py` recency-weighted shares and shrunk rates
- `src/nfl_model/availability.py` who is expected to play, share renormalization
- `src/nfl_model/questionable.py` Questionable players' chance to play and production (0017)
- `src/nfl_model/matchup.py`  opponent points allowed by position (0018)
- `src/nfl_model/roles.py`    depth chart roles, team role curves (0014)
- `src/nfl_model/model.py`    team volume models and the two projections
- `src/nfl_model/backtest.py` tuning, walk-forward test, model card
- `src/nfl_model/significance.py` week-clustered bootstrap intervals for model comparisons
- `src/nfl_model/live.py`     projections for an upcoming week
- `src/nfl_model/league.py`   Sleeper lineup, close calls, waivers
- `src/nfl_model/screen.py`   the start/sit page built after each league run (template `start_sit.html`)
- `src/nfl_model/scout.py`    how league members draft, from past drafts (template `scout.html`)
- `src/nfl_model/lasts.py`    chance a player lasts until your next pick (0025)
- `src/nfl_model/lasts_backtest.py` test of those chances on the league's past drafts
- `src/nfl_model/draft_odds.py` those chances for a live draft, used by the command and the Live draft tab in `draft/`
- `src/nfl_model/draft_sim.py` whole-draft simulation page, probabilities for every pick (0026, template `draft_sim.html`)
- `src/nfl_model/lines.py`    Kalshi ladders to spread and total
- `src/nfl_model/sleeper.py`  Sleeper API
- `src/nfl_model/scoring.py`  league scoring
- `src/nfl_model/refresh.py`  scheduled refresh: sports_db freshness check, dbt build
- `src/nfl_model/alerts.py`   Discord alerts and lineup posts
- `src/nfl_model/record.py`   hourly Kalshi line and player prop recorder (0011, 0015)
- `src/nfl_model/props.py`    Kalshi player prop markets (0015)
- `src/nfl_model/projlog.py`  live projection log for the 2026 forward test (0019)
- `src/nfl_model/kdef.py`     kickers and team defenses as stat lines from the lines (0021)
- `src/nfl_model/kdef_backtest.py` K/DEF walk-forward test against Sleeper, card fits
- `src/nfl_model/simulate.py` game simulation, ranges (0012)
- `src/nfl_model/sim_backtest.py` calibration and test of the ranges
- `src/nfl_model/ratings.py`  team ratings from lines, for future games with no line (0020)
- `draft/`                    draft board: ingestion, its own dbt project (`ff_dbt`), Dash app (0024)
- `model/model_card.json`     the live model (written by backtest, committed to deploy)
- `deploy/`                   VM setup scripts, crontab, VM runbook (0010)
- `tests/`                    pytest
- `docs/`                     architecture, data, model, backtest, league tool, runbook, decisions

## Commands
- Install: `uv sync`
- dbt: `cd dbt && set -a && source ../.env && set +a && uv run dbt build --profiles-dir .`
- Backtest: `uv run nflm backtest` (add `--skip-tune` to reuse the last tuned params, `--refresh` to re-read BigQuery)
- League: `uv run nflm league [--week N] [--user NAME] [--league-id ID] [--refresh] [--discord]`
- Refresh (cron on the VM): `uv run nflm refresh [--force]`
- Record Kalshi lines (cron on the VM, hourly): `uv run nflm record-lines`
- Log live projections (cron on the VM, daily 15:00 and Sunday 16:45 UTC): `uv run nflm log-projections`
- Kickers and defenses: `uv run nflm kdef-backtest` (fits on 2010 to S-1, tests 2019-2025 against Sleeper, writes `kdef` into the model card)
- Simulation ranges: `uv run nflm sim-backtest` (tunes on 2012-2018, tests 2019-2025, writes `sim`, `sim_tails`, `range_mix`, `residual_table` into the model card)
- Team ratings for future lines: `uv run nflm ratings-backtest` (tunes on 2012-2017, tests 2019-2025, writes `ratings` into the model card)
- Scouting report: `uv run nflm scout [--user NAME] [--league-id ID]` (writes `output/scout/scout.html`)
- Draft odds: `uv run nflm draft-odds [--user NAME] [--at-pick N]`; test with `uv run nflm lasts-backtest`
- Draft simulation: `uv run nflm draft-sim [--user NAME] [--at-pick N] [--sims N]` (writes `output/lasts/draft_sim.html`)
- Draft board: `cd draft && uv run --group draft python dashboard_app/app.py` (port 8051, see `draft/README.md`)
- Test: `uv run pytest`
- Lint and format: `uv run ruff check src tests --fix && uv run ruff format src tests`

## Point-in-time rules
- A projection for game G uses only games before G. `features.lagged_wsum` excludes the current row. Keep it that way, and keep `tests/test_features.py` passing.
- Team volume models for season S fit on seasons before S (backtest) or games before the week's first kickoff (live).
- Tuned parameters come from 2012-2017 only; availability strength and roles from 2016-2018. Blend weights for season S come from 2018 to S-1. (0005, 0009)
- "Expected to play" uses only pregame information: roster status, injury report known before kickoff, or Sleeper's injury status live. `played` adds placeholder rows and is never a feature. (0009)
- Questionable rates (chance to play, production when playing) come from 2016-2018 and the last practice status known before kickoff. Judge them on the backtest's `expected` rows, where players who sat score 0; Sleeper's stored projections cannot score those rows, since they vanish for players who sat. (0017)
- Depth chart tiers come from charts public before kickoff (`int_player_game_depth`). Live feature rows must hold each player-game once; `live.project_week` fails otherwise. (0014)
- Lines in backtests are nflverse closing lines. Live weeks use Kalshi first. (0002, 0008)

## Modeling rules
- Projections are stat lines. Points always come from `scoring.fantasy_points` with the league's own settings. (0007)
- The only level adjustment is the median shift after blending, one constant per position, picked after the weight. Any other calibration must beat the current blend's MAE in the backtest. (0006, 0016)
- After the blend, the matchup term adds weight x the opponent's points allowed to the player's position, the weight fit without an intercept on earlier seasons' blend misses. (0018)
- Report a model change with the full `nflm backtest` summary, not one season or one position.
- The 2026 forward test (`nflm_raw.projection_snapshots`) is the clean test: its metric is fixed in decision 0019 and is read at the end of the regular season, not used to tune mid-season. (0019)
- Judge ranges by pinball loss and coverage on 2019-2025 (`nflm sim-backtest`). After `nflm backtest`, rerun `nflm sim-backtest`: the ranges are tuned on the projections.
- A tuned value on the edge of its grid means the grid is too narrow. Widen it and rerun.

## Data rules
- Never write to sports_db. Only code in `draft/` writes to `ff_raw` and `ff_marts`.
- `nflm_raw` is append-only and shared by every environment. Never update, delete or truncate it. (0011)
- Select named columns from sports_db raw tables. Never `select *` from raw.
- A Sleeper ID that maps to two gsis IDs, or the reverse, is dropped, never guessed. (0004)

## Secrets
- `.env` and `draft/.env` hold config and your league ID. Both are gitignored. Never print them.
- The repo is public: no league IDs or member names in committed files.
- No API keys are needed. Sleeper and Kalshi reads are public.

## Git
- Conventional Commits: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`.
- Generated outputs stay in `output/` and `data/cache/`, both gitignored. `data/adp/` is gitignored too, but holds draft-day ADP that cannot be fetched again: never delete it. (0025)
- `model/model_card.json` is committed on purpose: committing it deploys a new model to the VM.

## Environments (0010)
- Laptops: dbt target `dev`, dataset `nflm_dev`, reading sports_db `dev_staging`.
- The VM: target `prod`, dataset `nflm`, reading sports_db `staging`. Never build `prod` from a laptop
  except to test a deploy change.

## How to work
- Before editing, list the plan in 3 to 5 bullets and the files you will touch.
- After changing features or the model: `uv run pytest`, then `uv run nflm backtest`, then compare with `docs/backtest.md`.
- After changing dbt: `dbt build` and check that every test passes or warns for a documented reason.
- Update the docs in `docs/` in the same change.
