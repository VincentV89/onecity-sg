# Join map — release {{release_id}}

Always join on mode AND code; a bus stop code and a train station code can never be compared directly.

| From | To | Condition | Cardinality |
|---|---|---|---|
| fact_od (origin) | dim_node | `fact_od.mode = dim_node.mode AND fact_od.origin_code = dim_node.node_code` | many-to-one |
| fact_od (destination) | dim_node | `fact_od.mode = dim_node.mode AND fact_od.destination_code = dim_node.node_code` | many-to-one |
| fact_node | dim_node | `fact_node.mode = dim_node.mode AND fact_node.node_code = dim_node.node_code` | many-to-one |
| dim_node | dim_area | `dim_node.area_id = dim_area.area_id` | many-to-one (null area_id does not join) |
| fact_od / fact_node | dim_calendar | `year_month` and `day_type` | many-to-one |
| dim_station_alias | dim_node | `dim_station_alias.node_code = dim_node.node_code` with `dim_node.mode = 'TRAIN'` | many-to-one |

To filter by origin and destination geography, join `dim_node` twice with different aliases (one for the
origin role, one for the destination role). The node dimension has exactly one row per (mode, node_code),
so these joins do not fan out. Do not join `fact_od` to `fact_node`: they are different measures at
different grains. Composite interchange codes are single nodes; never split them into several rows.
