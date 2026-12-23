{{ config(materialized='view') }}

select
    cast(season as int64) as season,
    cast(full_name as string) as full_name,
    lower(regexp_replace(full_name, r'[^a-zA-Z0-9]', '')) as name_key,
    cast(position as string) as position,
    cast(adp_espn as float64) as adp_espn,
    cast(percent_owned as float64) as percent_owned,
    cast(injury_status_espn as string) as injury_status_espn
from {{ source('ff_raw', 'raw_adp_espn') }}
