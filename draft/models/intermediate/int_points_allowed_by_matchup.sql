{{ config(materialized='view') }}

-- Attributes each player's actual fantasy points to the *opponent* they were
-- scored against that week (not their own team) -- the building block for
-- "how many points does this defense give up to this position." Summed
-- across players of the same position in the same game (e.g. both a
-- team's RB1 and RB2 contribute to that defense's points-allowed-to-RB
-- for that week), which is the standard "points allowed to position" shape
-- fantasy sites publish.
with weeks as (
    select player_id, season, week, position, actual_points
    from {{ ref('fct_player_week') }}
    where actual_points is not null
),

matchups as (
    select player_id, season, week, opponent
    from {{ ref('stg_weekly_matchups') }}
)

select
    matchups.opponent as defense_team,
    weeks.season,
    weeks.week,
    weeks.position,
    sum(weeks.actual_points) as points_allowed
from weeks
inner join matchups
    on weeks.player_id = matchups.player_id
    and weeks.season = matchups.season
    and weeks.week = matchups.week
group by matchups.opponent, weeks.season, weeks.week, weeks.position
