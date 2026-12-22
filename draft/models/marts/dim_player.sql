{{ config(materialized='table') }}

select
    player_id,
    full_name,
    position,
    team,
    status,
    years_exp,
    is_active,
    depth_chart_position,
    depth_chart_order,
    injury_status,
    injury_body_part,
    injury_notes
from {{ ref('stg_players') }}
