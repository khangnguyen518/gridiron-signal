{{ config(materialized='view') }}

-- FantasyFootballCalculator uses "PK" for kicker (Sleeper/our schema uses
-- "K") and has no player ID that lines up with Sleeper's -- name_key
-- (lowercased, punctuation stripped) is what int_ffc_adp_matched joins on
-- for everyone except defenses, which match on team instead (see there).
select
    cast(season as int64) as season,
    case when position = 'PK' then 'K' else position end as position,
    cast(team as string) as team,
    cast(name as string) as ffc_name,
    lower(regexp_replace(name, r'[^a-zA-Z0-9]', '')) as name_key,
    cast(adp as float64) as adp_ffc,
    cast(times_drafted as int64) as ffc_times_drafted
from {{ source('ff_raw', 'raw_adp_ffc') }}
