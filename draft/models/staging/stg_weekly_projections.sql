{{ config(materialized='view') }}

select
    cast(player_id as string) as player_id,
    cast(season as int64) as season,
    cast(week as int64) as week,
    cast(stat_name as string) as stat_name,
    cast(stat_value as float64) as stat_value
from {{ source('ff_raw', 'raw_weekly_projections') }}
