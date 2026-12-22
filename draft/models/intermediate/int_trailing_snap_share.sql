{{ config(materialized='view') }}

-- Grain: player_id. Trailing 4-game average snap share, picking the most
-- recent 4 games with a real snap_share regardless of season boundary (so
-- this reflects current role even between seasons, e.g. right now it's
-- each player's final 4 games of 2025 since 2026 hasn't kicked off yet).
-- 4 games was picked empirically, not by convention: backtested trailing
-- windows of 1/2/3/4/5/6/8 games against next-game snap_share across all
-- of 2018-2025 (see conversation) -- 4 games had the lowest MAE (0.1218)
-- and highest correlation (0.8187) to the following game's actual snap
-- share. 1 game is noisier (corr 0.80); 6-8 games is too stale to react to
-- a role change (corr back down to 0.80-0.81).
with recent_snaps as (
    select player_id, season, week, snap_share
    from {{ ref('fct_player_week') }}
    where snap_share is not null
    qualify row_number() over (
        partition by player_id order by season desc, week desc
    ) <= 4
)

select
    player_id,
    avg(snap_share) as trailing_snap_share_avg,
    count(*) as trailing_games_used
from recent_snaps
group by player_id
