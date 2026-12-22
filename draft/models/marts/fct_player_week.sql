{{ config(materialized='table') }}

-- Grain: one row per player, per season, per week, per league (a league's
-- scoring settings are what turn raw stats into actual_points/
-- projected_points, so the same player-week can legitimately have different
-- point totals under different leagues -- see int_weekly_actual_points.sql).
with actual as (
    select * from {{ ref('int_weekly_actual_points') }}
),

projected as (
    select * from {{ ref('int_weekly_projected_points') }}
),

combined as (
    select
        coalesce(actual.player_id, projected.player_id) as player_id,
        coalesce(actual.season, projected.season) as season,
        coalesce(actual.week, projected.week) as week,
        coalesce(actual.league_id, projected.league_id) as league_id,
        actual.actual_points,
        projected.projected_points
    from actual
    full outer join projected
        on actual.player_id = projected.player_id
        and actual.season = projected.season
        and actual.week = projected.week
        and actual.league_id = projected.league_id
)

select
    combined.player_id,
    combined.season,
    combined.week,
    combined.league_id,
    player.full_name,
    player.position,
    player.team,
    combined.actual_points,
    combined.projected_points,
    combined.actual_points - combined.projected_points as points_diff,
    supp.games_played,
    supp.rush_att,
    supp.rec_tgt,
    supp.receptions,
    supp.pass_att,
    supp.rush_yd,
    supp.rush_yards_per_att,
    supp.rush_td,
    supp.rush_red_zone_att,
    supp.rec_yd,
    supp.rec_yards_per_target,
    supp.rec_td,
    supp.pass_yd,
    supp.pass_td,
    supp.snap_share
from combined
left join {{ ref('dim_player') }} as player on combined.player_id = player.player_id
left join {{ ref('int_weekly_supplemental_stats') }} as supp
    on combined.player_id = supp.player_id
    and combined.season = supp.season
    and combined.week = supp.week
