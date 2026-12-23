# 0024. The draft helper lives in this repo, in draft/

- Status: Accepted
- Date: 2026-12-22

## Context
fantasy-football-draft-helper was a separate folder with no git history. This repo already reads its
marts for Sleeper projections and league-scored actuals, and a draft tool needs both sides.

## Decision
- The helper's code lives in `draft/`: ingestion, its own dbt project (`ff_dbt`) and the Dash board.
- It keeps its datasets, `ff_raw` and `ff_marts`. Only code in `draft/` writes to them.
- `src/nfl_model/` and `dbt/` still read `ff_marts` only, through the `ff` dbt source.
- Its extra packages are in the uv group `draft`, so the VM does not install them.

## Why
- The code gets version control, and one repo covers draft day through the season.
- Keeping the dbt projects and datasets apart means the move changes no table the model reads.

## Consequences
- The Dash board imports `nfl_model.draft_odds` for its Live Draft tab. `src/nfl_model/` imports nothing from `draft/`.
- Amends 0001: the draft helper is no longer a separate repo. sports_db is unchanged.
- Two dbt projects in one repo. `draft/` uses the `ff_dbt` profile in `~/.dbt/profiles.yml`.
- This repo is public. League IDs, member names and the community rankings sheet stay out of git.
