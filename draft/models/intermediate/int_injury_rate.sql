{{ config(materialized='view') }}

-- Grain: player_id. "Games missed" over the last 3 completed seasons, as a
-- share of the player's team's games over that span -- a durability proxy
-- derived entirely from data already in the warehouse (no new ingestion).
--
-- Caveat this doesn't distinguish medical injury from a healthy scratch or
-- a backup who simply never earned playing time -- it's "games missed
-- while rostered on a team that played," not a confirmed-injury count.
-- Treat a high rate on an established starter as a real durability signal;
-- treat it with more skepticism for a career backup.
{% set current_season = var('current_season') %}
{% set start_season = current_season - 3 %}
{% set end_season = current_season - 1 %}

with team_games as (
    -- One row per (season, team, week) a team actually played -- derived
    -- from stg_weekly_matchups, which already carries each player's real
    -- per-week team (not dim_player's single current-team snapshot, which
    -- would be wrong for anyone who's ever been traded).
    select distinct season, team, week
    from {{ ref('stg_weekly_matchups') }}
    where season between {{ start_season }} and {{ end_season }}
),

team_games_played as (
    select season, team, count(distinct week) as team_games_played
    from team_games
    group by season, team
),

-- A player's "team of record" for a season is whichever team they
-- appeared with most that season -- handles a mid-season trade
-- reasonably (majority team), though a near-even split would still pick
-- one side somewhat arbitrarily.
player_primary_team as (
    select player_id, season, team
    from (
        select
            player_id, season, team,
            count(distinct week) as weeks_on_team
        from {{ ref('stg_weekly_matchups') }}
        where season between {{ start_season }} and {{ end_season }}
        group by player_id, season, team
    )
    qualify row_number() over (partition by player_id, season order by weeks_on_team desc) = 1
),

player_games_played as (
    select player_id, season, count(actual_points) as player_games_played
    from {{ ref('fct_player_week') }}
    where season between {{ start_season }} and {{ end_season }}
        and actual_points is not null
    group by player_id, season
),

player_season_missed as (
    select
        player_primary_team.player_id,
        player_primary_team.season,
        team_games_played.team_games_played,
        coalesce(player_games_played.player_games_played, 0) as player_games_played,
        greatest(
            team_games_played.team_games_played - coalesce(player_games_played.player_games_played, 0),
            0
        ) as games_missed
    from player_primary_team
    inner join team_games_played
        on player_primary_team.season = team_games_played.season
        and player_primary_team.team = team_games_played.team
    left join player_games_played
        on player_primary_team.player_id = player_games_played.player_id
        and player_primary_team.season = player_games_played.season
)

select
    player_id,
    sum(team_games_played) as recent_team_games,
    sum(player_games_played) as recent_player_games,
    sum(games_missed) as recent_games_missed,
    safe_divide(sum(games_missed), sum(team_games_played)) as injury_rate
from player_season_missed
group by player_id
