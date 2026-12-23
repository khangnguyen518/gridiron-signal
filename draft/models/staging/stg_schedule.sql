{{ config(materialized='view') }}

select
    cast(season as int64) as season,
    cast(week as int64) as week,
    cast(team as string) as team,
    cast(opponent as string) as opponent,
    cast(game_date as timestamp) as game_date
from {{ source('ff_raw', 'raw_schedule') }}
