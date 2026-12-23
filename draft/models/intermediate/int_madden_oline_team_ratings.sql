{{ config(materialized='view') }}

-- Grain: team. Estimates each team's starting O-line quality from the most
-- recently available Madden ratings season (see stg_madden_oline_ratings.sql
-- -- the source has no per-slot LT/LG/C/RG/RT breakdown or starter flag).
-- The 5 highest-Overall-Rating O-line players per team are treated as the
-- starters (backups are reliably lower-rated in Madden), then averaged for
-- Pass Block / Run Block.
--
-- Uses whichever season is the MAX available in the raw table, not
-- {{ var('current_season') }} -- the source repo's own update workflow only
-- runs a few times a year (Aug/Sept, when a new Madden edition typically
-- drops), so its newest file can lag the actual current season by several
-- months (confirmed directly: as of this model's creation, Madden 27 /
-- season 2026 wasn't published there yet, so this resolves to season
-- 2025's ratings -- see ARCHITECTURE.md and
-- ingestion/run_madden_fetch_cron.sh, which re-pulls this closer to draft
-- day).
with latest_season as (
    select max(season) as season from {{ ref('stg_madden_oline_ratings') }}
),

starters as (
    select ratings.*
    from {{ ref('stg_madden_oline_ratings') }} as ratings
    inner join latest_season on ratings.season = latest_season.season
    qualify row_number() over (partition by ratings.team order by ratings.overall_rating desc) <= 5
)

select
    team,
    any_value(season) as oline_ratings_season,
    avg(pass_block_rating) as oline_avg_pass_block,
    avg(run_block_rating) as oline_avg_run_block
from starters
group by team
