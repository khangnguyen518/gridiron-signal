-- fails if any (defense_team, season, position) combination repeats in
-- fct_defense_vs_position -- that's this mart's stated grain
select defense_team, season, position, count(*) as row_count
from {{ ref('fct_defense_vs_position') }}
group by defense_team, season, position
having count(*) > 1
