{{ config(materialized='view') }}

-- JuiceBoxOne's community draft-values sheet (manually refreshed -- see
-- ingestion/load_community_rankings.py). No ID that lines up with Sleeper's
-- player_id, so name_key (lowercased, punctuation stripped) is what
-- int_community_rankings_matched joins on, same approach as the FFC ADP
-- match (see int_ffc_adp_matched.sql).
select
    cast(season as int64) as season,
    cast(full_name as string) as full_name,
    lower(regexp_replace(full_name, r'[^a-zA-Z0-9]', '')) as name_key,
    cast(team as string) as team,
    cast(position as string) as position,
    cast(bye_week as int64) as bye_week,
    cast(rank_fantasypros as float64) as rank_fantasypros,
    cast(rank_espn as float64) as rank_espn,
    cast(rank_sleeper_community as float64) as rank_sleeper_community,
    cast(rank_yahoo as float64) as rank_yahoo,
    cast(rank_average as float64) as rank_average,
    cast(landmine_score as float64) as landmine_score
from {{ source('ff_raw', 'raw_community_rankings') }}
