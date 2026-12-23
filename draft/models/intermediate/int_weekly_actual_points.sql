-- view: cheap to recompute, and this is where the actual business logic
-- (league-specific point scoring) lives, per project standards.
{{ config(materialized='view') }}

-- Joins raw stat categories to each configured league's scoring_settings by
-- stat_name only (not season): scoring_settings only carries the *current*
-- league configuration, and we apply it uniformly across every backfilled
-- season -- correct as long as the league's scoring hasn't changed since
-- 2018 (see project README). A stat_name with no matching scoring rule
-- (snap counts, position ranks, etc.) simply drops out of this join, which
-- is intentional -- those aren't point-scoring categories.
with stats as (
    select * from {{ ref('stg_weekly_stats') }}
),

scoring as (
    select * from {{ ref('stg_league_scoring_settings') }}
),

scored as (
    select
        stats.player_id,
        stats.season,
        stats.week,
        scoring.league_id,
        stats.stat_name,
        stats.stat_value * scoring.points_per_unit as scored_points
    from stats
    inner join scoring on stats.stat_name = scoring.stat_name
)

select
    player_id,
    season,
    week,
    league_id,
    sum(scored_points) as actual_points
from scored
group by player_id, season, week, league_id
