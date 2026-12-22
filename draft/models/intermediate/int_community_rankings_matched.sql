{{ config(materialized='view') }}

-- Reconciles the community rankings sheet onto our player_id space via
-- normalized-name matching (no DEF/K rows in that sheet, so unlike
-- int_ffc_adp_matched there's no team+position shortcut needed/available).
with players as (
    select
        player_id,
        lower(regexp_replace(full_name, r'[^a-zA-Z0-9]', '')) as name_key
    from {{ ref('dim_player') }}
),

rankings as (
    select * from {{ ref('stg_community_rankings') }}
    where season = {{ var('current_season') }}
)

select
    players.player_id,
    rankings.rank_yahoo,
    rankings.rank_fantasypros,
    rankings.rank_espn,
    rankings.rank_sleeper_community,
    rankings.rank_average,
    rankings.landmine_score
from players
inner join rankings on players.name_key = rankings.name_key
