{{ config(materialized='view') }}

-- One row per O-line-position player per team, from
-- theedgepredictor/nfl-madden-data (see ingestion/fetch_madden_oline_ratings.py).
-- No per-slot (LT/LG/C/RG/RT) breakdown or starter flag in the source --
-- identifying likely starters happens downstream in
-- int_madden_oline_starters.sql.
select
    cast(season as int64) as season,
    cast(team as string) as team,
    cast(player_name as string) as player_name,
    cast(overall_rating as float64) as overall_rating,
    cast(pass_block_rating as float64) as pass_block_rating,
    cast(run_block_rating as float64) as run_block_rating
from {{ source('ff_raw', 'raw_madden_oline_ratings') }}
