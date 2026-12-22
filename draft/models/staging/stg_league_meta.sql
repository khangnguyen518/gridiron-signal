{{ config(materialized='view') }}

select
    cast(league_id as string) as league_id,
    cast(season as int64) as season,
    cast(name as string) as name,
    cast(num_teams as int64) as num_teams,
    cast(roster_positions as string) as roster_positions
from {{ source('ff_raw', 'raw_league_meta') }}
