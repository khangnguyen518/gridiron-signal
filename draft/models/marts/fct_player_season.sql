{{ config(materialized='table') }}

-- Grain: one row per player, per season, per league.
with weeks as (
    select * from {{ ref('fct_player_week') }}
),

aggregated as (
    select
        player_id,
        season,
        league_id,
        any_value(full_name) as full_name,
        any_value(position) as position,
        any_value(team) as team,
        count(actual_points) as games_played,
        sum(actual_points) as total_actual_points,
        -- Restricted to weeks the player actually played (actual_points
        -- not null), not every week they had *any* projection -- Sleeper
        -- still returns a projected_points row for players who never
        -- suited up that week (inactive, practice squad, etc: 1,000+ such
        -- "phantom" rows per season system-wide), so summing every
        -- projected week here would inflate this relative to games_played
        -- and unfairly tank points_per_game - projected-per-game
        -- comparisons for bench-heavy players who were speculatively
        -- projected for games they never actually played.
        sum(case when actual_points is not null then projected_points end) as total_projected_points,
        safe_divide(sum(actual_points), count(actual_points)) as points_per_game,
        -- Consistency metric: week-to-week variance in actual points for
        -- games actually played. A low stddev for a similar points-per-game
        -- average signals a "safer" weekly floor than a boom/bust player.
        stddev(actual_points) as points_stddev
    from weeks
    group by player_id, season, league_id
)

select
    *,
    rank() over (
        partition by season, position order by total_actual_points desc
    ) as positional_rank
from aggregated
