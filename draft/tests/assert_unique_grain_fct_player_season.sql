-- fails if any (player_id, season, league_id) combination repeats in
-- fct_player_season -- that's this mart's stated grain
select player_id, season, league_id, count(*) as row_count
from {{ ref('fct_player_season') }}
group by player_id, season, league_id
having count(*) > 1
