{{ config(materialized='table') }}

-- Grain: one row per player, per league, for {{ var('current_season') }}.
-- projected_points_per_game aggregates across all 18 weeks of the current
-- season's projections -- an earlier version of this model took only the
-- single earliest not-yet-played week (week 1's preseason projection
-- before the season starts), which is a weak signal for a draft decision:
-- it's one game, not a season outlook, and doesn't reflect a player's
-- full-season workload/role. Falls back to last season's points-per-game
-- for players with no current-season projection yet (e.g. rookies Sleeper
-- hasn't projected).
{% set current_season = var('current_season') %}

with current_season_weeks as (
    select *
    from {{ ref('fct_player_week') }}
    where season = {{ current_season }}
),

season_projection as (
    select
        player_id,
        league_id,
        avg(projected_points) as projected_points_per_game,
        count(projected_points) as weeks_projected
    from current_season_weeks
    where projected_points is not null
    group by player_id, league_id
),

bye_weeks as (
    select team, bye_week
    from {{ ref('int_bye_weeks') }}
    where season = {{ current_season }}
),

-- Full-season strength of schedule, not just "how tough is week 1" -- a
-- draft decision is for the whole season, so this averages, across every
-- one of the player's {{ current_season }} opponents (all 17, from
-- stg_schedule), how tough that opponent's defense has been against this
-- position. Uses a 3-SEASON trailing average per opponent (not just last
-- season) -- backtested trailing windows of 1-4 seasons of
-- fct_defense_vs_position against the following season's real value
-- across all of 2018-2025: unlike an individual's snap share, a team
-- defense's quality persists more year to year (scheme/front-office
-- continuity), so accuracy improved monotonically with more history
-- (1yr MAE 2.66 -> 3yr MAE 2.26, corr 0.934 -> 0.951), with diminishing
-- returns and shrinking sample past 3 seasons.
opponent_recent_defense as (
    select
        defense_team,
        position,
        avg(avg_points_allowed_per_game) as trailing_avg_points_allowed
    from {{ ref('fct_defense_vs_position') }}
    where season between {{ current_season - 3 }} and {{ current_season - 1 }}
    group by defense_team, position
),

season_schedule as (
    select player.player_id, player.position, sched.opponent
    from {{ ref('dim_player') }} as player
    inner join {{ ref('stg_schedule') }} as sched
        on player.team = sched.team and sched.season = {{ current_season }}
),

season_sos as (
    select
        season_schedule.player_id,
        any_value(season_schedule.position) as position,
        avg(dvp.trailing_avg_points_allowed) as season_sos_avg_points_allowed,
        count(dvp.trailing_avg_points_allowed) as season_sos_opponents_matched
    from season_schedule
    left join opponent_recent_defense as dvp
        on season_schedule.opponent = dvp.defense_team
        and season_schedule.position = dvp.position
    group by season_schedule.player_id
),

season_sos_ranked as (
    select
        player_id,
        season_sos_avg_points_allowed,
        season_sos_opponents_matched,
        rank() over (
            partition by position
            order by season_sos_avg_points_allowed asc
        ) as season_sos_rank
    from season_sos
    where season_sos_avg_points_allowed is not null
),

-- Named adp_sleeper (not the raw Sleeper stat_name adp_dd_ppr) since this
-- now sits alongside adp_ffc/rank_yahoo/rank_sleeper_community -- "dd_ppr"
-- is meaningless to anyone reading the mart without knowing Sleeper's
-- internal field naming.
--
-- adp_dd_ppr is NOT a stable "current live ADP" value repeated identically
-- across every week's projection row for a player -- checked directly
-- (e.g. James Conner across weeks 1-18 of the 2026 season ranged
-- 255-330, with a stray 1000/sentinel glitch at week 14), which reads like
-- Sleeper's per-week cache shards refresh independently rather than all
-- reflecting one canonical live number. Picking any single week (the
-- original version of this model took week 1) bakes in whatever staleness
-- or glitch happened to be in that one shard -- e.g. it disagreed with
-- JuiceBoxOne's community sheet's own Sleeper rank by 200+ spots for
-- several backup RBs. Taking the median across all real (non-sentinel)
-- weeks is far more robust to a single noisy/glitched shard.
adp_real_values as (
    select player_id, stat_value
    from {{ ref('stg_weekly_projections') }}
    where season = {{ current_season }}
        and stat_name = 'adp_dd_ppr'
        and stat_value < 999
),

adp_median as (
    select player_id, approx_quantiles(stat_value, 2)[offset(1)] as adp_sleeper
    from adp_real_values
    group by player_id
),

adp_sentinel_only as (
    -- Players where every single week came back >= 999 (Sleeper has never
    -- given them a real ADP) -- preserve that as-is so they still sort to
    -- the bottom, rather than getting excluded by the < 999 filter above.
    select player_id, min(stat_value) as adp_sleeper
    from {{ ref('stg_weekly_projections') }}
    where season = {{ current_season }}
        and stat_name = 'adp_dd_ppr'
    group by player_id
    having max(case when stat_value < 999 then 1 else 0 end) = 0
),

adp as (
    select * from adp_median
    union all
    select * from adp_sentinel_only
),

ffc_adp as (
    select player_id, adp_ffc, ffc_times_drafted
    from {{ ref('int_ffc_adp_matched') }}
),

espn_adp as (
    select player_id, adp_espn, percent_owned, injury_status_espn
    from {{ ref('int_espn_adp_matched') }}
),

community as (
    select player_id, rank_yahoo, rank_fantasypros, rank_espn, rank_sleeper_community
    from {{ ref('int_community_rankings_matched') }}
),

-- Unpivoted so avg_adp/adp_median naturally ignore whichever source didn't
-- match a given player, rather than nulling out entirely. Only adp_median
-- (landmine_score's baseline) and avg_adp (the only ADP figure this mart
-- still exposes directly -- per-source adp_sleeper/adp_ffc/adp_espn and
-- adp_min/adp_max were removed as redundant clutter once avg_adp/avg_rank
-- existed) are actually used downstream.
adp_sources as (
    select player_id, adp_sleeper as adp_value from adp
    union all
    select player_id, adp_ffc as adp_value from ffc_adp
    union all
    select player_id, adp_espn as adp_value from espn_adp
),

adp_stats as (
    select
        player_id,
        approx_quantiles(adp_value, 2)[offset(1)] as adp_median,
        avg(adp_value) as avg_adp
    from adp_sources
    where adp_value is not null
    group by player_id
),

-- All 4 come from the same manually-refreshed community sheet (unlike
-- adp_sleeper/adp_ffc, which are live API pulls). Same unpivot-then-aggregate
-- shape so a player missing 1-3 of the 4 expert-rank sources still gets a
-- real average from whichever matched.
rank_sources as (
    select player_id, rank_yahoo as rank_value from community
    union all
    select player_id, rank_fantasypros as rank_value from community
    union all
    select player_id, rank_espn as rank_value from community
    union all
    select player_id, rank_sleeper_community as rank_value from community
),

rank_stats as (
    select player_id, avg(rank_value) as avg_rank
    from rank_sources
    where rank_value is not null
    group by player_id
),

-- RB-only: a backup running back (depth chart #2) on the same team as the
-- clear starter (depth chart #1) is a classic "handcuff" -- the player who
-- inherits a starter's volume if they're hurt. Not extended to other
-- positions -- backup WRs/TEs/QBs rarely step into anything close to a
-- starter's full role the way a backup RB does, so the term doesn't really
-- apply there.
handcuffs as (
    select backup.player_id, starter.full_name as handcuff_for
    from {{ ref('dim_player') }} as backup
    inner join {{ ref('dim_player') }} as starter
        on backup.team = starter.team
        and backup.position = starter.position
        and backup.depth_chart_order = 2
        and starter.depth_chart_order = 1
    where backup.position = 'RB'
),

oline_ratings as (
    select team, oline_ratings_season, oline_avg_pass_block, oline_avg_run_block
    from {{ ref('int_madden_oline_team_ratings') }}
),

last_season as (
    select
        player_id,
        league_id,
        games_played as last_season_games_played,
        total_actual_points as last_season_total_points,
        points_per_game as last_season_points_per_game,
        -- Guards projected_points_final's fallback below: a player who
        -- played only 1-2 games last season (e.g. a spot start filling in
        -- for an injured starter) can have a wildly unrepresentative
        -- points_per_game -- caught directly (Jameis Winston: 2 games,
        -- 12.04 + 33.24, averaging to 22.64 and ranking #1 QB overall on
        -- the board despite having zero 2026 projection at all). Requiring
        -- at least 4 games before trusting last season's PPG as a
        -- projection proxy is a blunt but transparent fix -- below that,
        -- this player has no usable fallback and won't make the board
        -- unless they do have a real current-season projection.
        case when games_played >= 4 then points_per_game end as last_season_points_per_game_trusted,
        points_stddev as last_season_points_stddev,
        -- fct_player_season only carries total_projected_points (a season
        -- sum); dividing by the same games_played used for points_per_game
        -- gives a directly comparable per-game figure on both sides.
        safe_divide(total_projected_points, games_played) as last_season_projected_points_per_game,
        points_per_game - safe_divide(total_projected_points, games_played) as last_season_avg_pts_vs_projected
    from {{ ref('fct_player_season') }}
    where season = {{ current_season - 1 }}
),

board as (
    select
        player.player_id,
        player.full_name,
        player.position,
        player.team,
        player.injury_status,
        player.injury_body_part,
        player.injury_notes,
        injury_rate.recent_team_games,
        injury_rate.recent_games_missed,
        injury_rate.injury_rate,
        player.depth_chart_position,
        player.depth_chart_order,
        trailing_snap.trailing_snap_share_avg,
        trailing_snap.trailing_games_used,
        bye_weeks.bye_week,
        season_sos_ranked.season_sos_avg_points_allowed,
        season_sos_ranked.season_sos_rank,
        season_sos_ranked.season_sos_opponents_matched,
        oline_ratings.oline_ratings_season,
        oline_ratings.oline_avg_pass_block,
        oline_ratings.oline_avg_run_block,
        handcuffs.handcuff_for,
        coalesce(season_projection.league_id, last_season.league_id) as league_id,
        coalesce(
            season_projection.projected_points_per_game,
            last_season.last_season_points_per_game_trusted
        ) as projected_points_final,
        season_projection.projected_points_per_game,
        season_projection.weeks_projected,
        last_season.last_season_games_played,
        last_season.last_season_total_points,
        last_season.last_season_points_per_game,
        last_season.last_season_points_stddev,
        last_season.last_season_projected_points_per_game,
        last_season.last_season_avg_pts_vs_projected,
        espn_adp.percent_owned as espn_percent_owned,
        espn_adp.injury_status_espn,
        adp_stats.avg_adp,
        rank_stats.avg_rank,
        -- Transparent, re-derivable replacement for the community sheet's
        -- opaque 0-10 landmine score: how much earlier the market is
        -- actually drafting this player (adp_median) than experts rank
        -- them (avg_rank). Positive = being drafted earlier than experts
        -- think they deserve (a "reach"/landmine); negative = drafted
        -- later than experts rank them (a value pick). Same units as
        -- both inputs (overall pick/rank number), so a landmine_score of
        -- 20 means "drafted 20 spots earlier than expert consensus."
        rank_stats.avg_rank - adp_stats.adp_median as landmine_score
    from {{ ref('dim_player') }} as player
    left join {{ ref('int_trailing_snap_share') }} as trailing_snap on player.player_id = trailing_snap.player_id
    left join {{ ref('int_injury_rate') }} as injury_rate on player.player_id = injury_rate.player_id
    left join bye_weeks on player.team = bye_weeks.team
    left join season_sos_ranked on player.player_id = season_sos_ranked.player_id
    left join oline_ratings on player.team = oline_ratings.team
    left join handcuffs on player.player_id = handcuffs.player_id
    left join season_projection on player.player_id = season_projection.player_id
    -- join on player_id only (not also league_id): when season_projection is
    -- entirely null for a player (no current-season projection yet), its
    -- league_id is null too, so requiring a league_id match here would
    -- silently drop the last-season fallback for exactly the players who
    -- need it most. Fine as long as there's one configured league (v1
    -- scope); multiple leagues would need this disambiguated further.
    left join last_season on player.player_id = last_season.player_id
    left join espn_adp on player.player_id = espn_adp.player_id
    left join adp_stats on player.player_id = adp_stats.player_id
    left join rank_stats on player.player_id = rank_stats.player_id
    where season_projection.projected_points_per_game is not null
        or last_season.last_season_points_per_game_trusted is not null
),

ranked as (
    select
        *,
        rank() over (
            partition by position order by projected_points_final desc
        ) as position_rank,
        projected_points_final - lag(projected_points_final) over (
            partition by position order by projected_points_final desc
        ) as points_gap_from_prev
    from board
),

-- Value-based drafting (VBD/VORP): a player's raw projected points aren't
-- directly comparable across positions (a QB and a TE don't compete for
-- the same roster spot), but their value ABOVE the replacement-level
-- player at their own position is -- that's what actually determines draft
-- priority. "Replacement level" here is the best player who would NOT be
-- starting anywhere leaguewide (rank = leaguewide_starters + 1, from
-- int_league_roster_construction.sql, itself derived from this league's
-- real roster_positions rather than a hardcoded assumption).
roster_construction as (
    select position, leaguewide_starters
    from {{ ref('int_league_roster_construction') }}
    where season = {{ current_season }}
),

vorp_baseline as (
    select ranked.position, ranked.projected_points_final as vorp_replacement_points
    from ranked
    inner join roster_construction
        on ranked.position = roster_construction.position
        and ranked.position_rank = roster_construction.leaguewide_starters + 1
),

-- Neither the population-wide stddev nor a position-wide average absolute
-- gap works as a threshold here: this data (a single week's projection,
-- coalesced with prior-season points-per-game -- both "per game" scale, ~0
-- to ~20) declines smoothly with no dramatic point-value cliffs, so a
-- gap measured in raw points either never trips (population stddev, tried
-- first) or is dominated by the long flat tail (a single position-wide
-- average gap, tried second -- collapsed the top of the board into one
-- tier while over-fragmenting the middle). A *relative* gap -- this
-- player's drop as a percentage of the player ranked just above them --
-- self-normalizes across the whole curve without needing a reference
-- statistic, and is the standard way sites like FantasyPros describe tier
-- breaks ("a 15% drop-off") in the first place.
gap_stats as (
    select
        ranked.*,
        safe_divide(
            abs(ranked.points_gap_from_prev),
            lag(ranked.projected_points_final) over (
                partition by ranked.position order by ranked.projected_points_final desc
            )
        ) as relative_gap_from_prev,
        vorp_baseline.vorp_replacement_points,
        ranked.projected_points_final - vorp_baseline.vorp_replacement_points as vorp
    from ranked
    left join vorp_baseline on ranked.position = vorp_baseline.position
),

tiered as (
    select
        *,
        case
            when position_rank = 1 then 1
            when relative_gap_from_prev > {{ var('tier_gap_relative_threshold') }} then 1
            else 0
        end as is_tier_break
    from gap_stats
)

select
    player_id,
    full_name,
    position,
    team,
    injury_status,
    injury_body_part,
    injury_notes,
    recent_team_games,
    recent_games_missed,
    injury_rate,
    depth_chart_position,
    depth_chart_order,
    trailing_snap_share_avg,
    trailing_games_used,
    bye_week,
    season_sos_avg_points_allowed,
    season_sos_rank,
    season_sos_opponents_matched,
    oline_ratings_season,
    oline_avg_pass_block,
    oline_avg_run_block,
    handcuff_for,
    league_id,
    {{ current_season }} as season,
    projected_points_final as projected_points,
    projected_points_per_game,
    weeks_projected,
    last_season_games_played,
    last_season_total_points,
    last_season_points_per_game,
    last_season_points_stddev,
    last_season_projected_points_per_game,
    last_season_avg_pts_vs_projected,
    espn_percent_owned,
    injury_status_espn,
    avg_adp,
    avg_rank,
    landmine_score,
    vorp_replacement_points,
    vorp,
    position_rank,
    sum(is_tier_break) over (
        partition by position order by position_rank
        rows between unbounded preceding and current row
    ) as position_tier
from tiered
