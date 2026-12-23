{{ config(materialized='view') }}

select
    cast(league_id as string) as league_id,
    cast(season as int64) as season,
    cast(stat_name as string) as stat_name,
    cast(points_per_unit as float64) as points_per_unit
from {{ source('ff_raw', 'raw_league_scoring_settings') }}
