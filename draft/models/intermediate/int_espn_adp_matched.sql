{{ config(materialized='view') }}

-- Reconciles ESPN's ADP rows onto our player_id space via normalized-name
-- matching (ESPN's numeric player id has no relationship to Sleeper's).
-- Unlike FFC, ESPN doesn't expose a team abbreviation in this payload, so
-- there's no team+position shortcut for defenses here -- straight name
-- matching for every position, same as the community sheet's approach.
with players as (
    select
        player_id,
        lower(regexp_replace(full_name, r'[^a-zA-Z0-9]', '')) as name_key
    from {{ ref('dim_player') }}
),

espn as (
    select * from {{ ref('stg_adp_espn') }}
    where season = {{ var('current_season') }}
)

select
    players.player_id,
    espn.adp_espn,
    espn.percent_owned,
    espn.injury_status_espn
from players
inner join espn on players.name_key = espn.name_key
-- ESPN's own player pool has genuine name collisions -- confirmed directly
-- (e.g. two "Justin Jefferson" entries: the real WR at 99.74% owned, and
-- an obscure duplicate at 2.14% owned), which fanned this join out to 2
-- rows for the same Sleeper player_id and broke fct_draft_board's grain.
-- Highest percent_owned per name is almost always the real/correct match;
-- for genuine ties between two obscure same-name players, either pick is
-- fine since both are effectively undrafted anyway.
qualify row_number() over (partition by players.player_id order by espn.percent_owned desc) = 1
