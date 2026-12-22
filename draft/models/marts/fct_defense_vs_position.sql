{{ config(materialized='table') }}

-- Grain: (defense_team, season, position). Season-to-date strength-of-
-- schedule / matchup-difficulty: how many fantasy points a defense gives up
-- to a position, on average, over the games played so far that season.
-- rank 1 = stingiest/toughest matchup for that position; higher rank =
-- more points allowed = an easier/better matchup for the offense.
--
-- This is NOT tied to a specific upcoming opponent/week -- we don't have an
-- NFL schedule source wired in, so it can't say "Team X's next opponent
-- ranks Y against RBs." It's the general "is this defense tough or soft
-- against this position" read, usable as a proxy once you know who a
-- player's next opponent is from any other source.
with agg as (
    select
        defense_team,
        season,
        position,
        count(distinct week) as games,
        sum(points_allowed) as total_points_allowed
    from {{ ref('int_points_allowed_by_matchup') }}
    group by defense_team, season, position
)

select
    defense_team,
    season,
    position,
    games,
    total_points_allowed,
    safe_divide(total_points_allowed, games) as avg_points_allowed_per_game,
    rank() over (
        partition by season, position
        order by safe_divide(total_points_allowed, games) asc
    ) as difficulty_rank
from agg
