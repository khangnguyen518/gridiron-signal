{{ config(materialized='view') }}

select
    cast(player_id as string) as player_id,
    cast(season as int64) as season,
    cast(week as int64) as week,
    cast(team as string) as team,
    cast(opponent as string) as opponent
from {{ source('ff_raw', 'raw_weekly_matchups') }}
