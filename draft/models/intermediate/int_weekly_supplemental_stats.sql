{{ config(materialized='view') }}

-- Pivots the subset of raw stat categories worth surfacing directly in the
-- drill-down/game-log views (volume, efficiency, snap share) from long to
-- wide, grain (player_id, season, week). Fantasy-point scoring itself lives
-- in int_weekly_actual_points/int_weekly_projected_points -- this is
-- context columns only, not points.
with stats as (
    select * from {{ ref('stg_weekly_stats') }}
),

pivoted as (
    select
        player_id,
        season,
        week,
        max(case when stat_name = 'gp' then stat_value end) as games_played,
        -- volume
        max(case when stat_name = 'rush_att' then stat_value end) as rush_att,
        max(case when stat_name = 'rec_tgt' then stat_value end) as rec_tgt,
        max(case when stat_name = 'rec' then stat_value end) as receptions,
        max(case when stat_name = 'pass_att' then stat_value end) as pass_att,
        -- efficiency / scoring
        max(case when stat_name = 'rush_yd' then stat_value end) as rush_yd,
        max(case when stat_name = 'rush_ypa' then stat_value end) as rush_yards_per_att,
        max(case when stat_name = 'rush_td' then stat_value end) as rush_td,
        max(case when stat_name = 'rush_rz_att' then stat_value end) as rush_red_zone_att,
        max(case when stat_name = 'rec_yd' then stat_value end) as rec_yd,
        max(case when stat_name = 'rec_ypt' then stat_value end) as rec_yards_per_target,
        max(case when stat_name = 'rec_td' then stat_value end) as rec_td,
        max(case when stat_name = 'pass_yd' then stat_value end) as pass_yd,
        max(case when stat_name = 'pass_td' then stat_value end) as pass_td,
        -- snap share (offensive snaps played / team's total offensive snaps)
        max(case when stat_name = 'off_snp' then stat_value end) as off_snaps,
        max(case when stat_name = 'tm_off_snp' then stat_value end) as team_off_snaps
    from stats
    group by player_id, season, week
)

select
    *,
    safe_divide(off_snaps, team_off_snaps) as snap_share
from pivoted
