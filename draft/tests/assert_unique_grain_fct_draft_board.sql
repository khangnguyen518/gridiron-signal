-- fails if any (player_id, league_id) combination repeats in
-- fct_draft_board -- that's this mart's stated grain
select player_id, league_id, count(*) as row_count
from {{ ref('fct_draft_board') }}
group by player_id, league_id
having count(*) > 1
