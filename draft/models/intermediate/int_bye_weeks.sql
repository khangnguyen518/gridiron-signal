{{ config(materialized='view') }}

-- Grain: (season, team). A team's bye week is whichever of weeks 1-18 they
-- don't appear in stg_schedule at all -- cross join every team against
-- every possible week, then find the week with no matching schedule row.
with teams as (
    select distinct season, team from {{ ref('stg_schedule') }}
),

all_weeks as (
    select week from unnest(generate_array(1, 18)) as week
),

team_weeks as (
    select teams.season, teams.team, all_weeks.week
    from teams
    cross join all_weeks
)

select
    team_weeks.season,
    team_weeks.team,
    team_weeks.week as bye_week
from team_weeks
left join {{ ref('stg_schedule') }} as sched
    on team_weeks.season = sched.season
    and team_weeks.team = sched.team
    and team_weeks.week = sched.week
where sched.opponent is null
