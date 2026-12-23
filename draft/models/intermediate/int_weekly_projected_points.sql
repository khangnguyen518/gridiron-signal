{{ config(materialized='view') }}

-- Same shape/logic as int_weekly_actual_points, against projections instead
-- of actual stats.
with projections as (
    select * from {{ ref('stg_weekly_projections') }}
),

scoring as (
    select * from {{ ref('stg_league_scoring_settings') }}
),

scored as (
    select
        projections.player_id,
        projections.season,
        projections.week,
        scoring.league_id,
        projections.stat_name,
        projections.stat_value * scoring.points_per_unit as scored_points
    from projections
    inner join scoring on projections.stat_name = scoring.stat_name
)

select
    player_id,
    season,
    week,
    league_id,
    sum(scored_points) as projected_points
from scored
group by player_id, season, week, league_id
