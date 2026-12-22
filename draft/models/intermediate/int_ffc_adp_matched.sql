{{ config(materialized='view') }}

-- Reconciles FantasyFootballCalculator's ADP rows onto our player_id space.
-- FFC has no ID that lines up with Sleeper's player_id, so this matches two
-- different ways: defenses match cleanly on (team, position) since there's
-- exactly one DEF per team; everyone else matches on a normalized name key
-- (lowercased, punctuation stripped) since that's the only thing FFC
-- reliably shares with our player dimension. Name matching is inherently
-- best-effort -- a handful of players may not match due to spelling/suffix
-- differences between the two sources.
with players as (
    select
        player_id, position, team,
        lower(regexp_replace(full_name, r'[^a-zA-Z0-9]', '')) as name_key
    from {{ ref('dim_player') }}
),

ffc as (
    select * from {{ ref('stg_adp_ffc') }}
    where season = {{ var('current_season') }}
),

def_matched as (
    select players.player_id, ffc.adp_ffc, ffc.ffc_times_drafted
    from players
    inner join ffc
        on players.position = 'DEF' and ffc.position = 'DEF' and players.team = ffc.team
),

name_matched as (
    select players.player_id, ffc.adp_ffc, ffc.ffc_times_drafted
    from players
    inner join ffc
        on players.position != 'DEF' and ffc.position != 'DEF' and players.name_key = ffc.name_key
)

select * from def_matched
union all
select * from name_matched
