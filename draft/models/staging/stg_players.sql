{{ config(materialized='view') }}

select
    cast(player_id as string) as player_id,
    cast(full_name as string) as full_name,
    cast(position as string) as position,
    cast(team as string) as team,
    cast(status as string) as status,
    cast(years_exp as int64) as years_exp,
    cast(active as bool) as is_active,
    cast(depth_chart_position as string) as depth_chart_position,
    cast(depth_chart_order as int64) as depth_chart_order,
    cast(injury_status as string) as injury_status,
    cast(injury_body_part as string) as injury_body_part,
    cast(injury_notes as string) as injury_notes
from {{ source('ff_raw', 'raw_players') }}
