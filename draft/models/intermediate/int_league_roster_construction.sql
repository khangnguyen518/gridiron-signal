{{ config(materialized='view') }}

-- Grain: (league_id, season, position). How many QB/RB/WR/TE/K/DEF starter
-- slots exist LEAGUEWIDE, derived directly from this league's real
-- roster_positions string (e.g. "QB,RB,RB,WR,WR,TE,FLEX,FLEX,K,DEF,BN,...")
-- rather than a hardcoded assumption -- this is what fct_draft_board's VORP
-- calculation uses to find each position's "replacement level" (the best
-- player NOT good enough to start anywhere leaguewide).
--
-- Dedicated slots (QB/RB/WR/TE/K/DEF) count directly. FLEX-type slots are
-- split evenly across their eligible positions -- e.g. one FLEX (RB/WR/TE
-- eligible in Sleeper) contributes 1/3 of a slot to each. This IS a stated
-- modeling assumption, not something empirically backtestable like this
-- project's trailing windows -- there's no real-world "correct" FLEX split
-- to verify against (a league might lean RB-heavy or WR-heavy in FLEX by
-- pure roster construction and team strategy). BN/IR aren't starter slots
-- and are excluded.
with slots as (
    select league_id, season, num_teams, trim(slot) as slot
    from {{ ref('stg_league_meta') }},
    unnest(split(roster_positions, ',')) as slot
),

flex_eligibility as (
    select 'FLEX' as slot, position, 3 as num_eligible from unnest(['RB', 'WR', 'TE']) as position
    union all
    select 'SUPER_FLEX' as slot, position, 4 as num_eligible from unnest(['QB', 'RB', 'WR', 'TE']) as position
    union all
    select 'WRRB_FLEX' as slot, position, 2 as num_eligible from unnest(['RB', 'WR']) as position
    union all
    select 'REC_FLEX' as slot, position, 2 as num_eligible from unnest(['WR', 'TE']) as position
),

dedicated as (
    select league_id, season, num_teams, slot as position, count(*) as slots_per_team
    from slots
    where slot in ('QB', 'RB', 'WR', 'TE', 'K', 'DEF')
    group by league_id, season, num_teams, slot
),

flex as (
    select
        slots.league_id,
        slots.season,
        slots.num_teams,
        flex_eligibility.position,
        sum(1.0 / flex_eligibility.num_eligible) as slots_per_team
    from slots
    inner join flex_eligibility on slots.slot = flex_eligibility.slot
    group by slots.league_id, slots.season, slots.num_teams, flex_eligibility.position
)

select
    coalesce(dedicated.league_id, flex.league_id) as league_id,
    coalesce(dedicated.season, flex.season) as season,
    coalesce(dedicated.position, flex.position) as position,
    round(
        (coalesce(dedicated.slots_per_team, 0) + coalesce(flex.slots_per_team, 0))
        * coalesce(dedicated.num_teams, flex.num_teams)
    ) as leaguewide_starters
from dedicated
full outer join flex
    on dedicated.league_id = flex.league_id
    and dedicated.season = flex.season
    and dedicated.position = flex.position
