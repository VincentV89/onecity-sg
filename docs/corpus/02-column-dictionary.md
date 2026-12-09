# Column dictionary — release {{release_id}}

| Table | Column | Type | Meaning |
|---|---|---|---|
| fact_od | year_month | varchar | Month of the aggregate in `YYYY-MM` (partition key). |
| fact_od | day_type | varchar | Published LTA day bucket: `WEEKDAY` or `WEEKENDS/HOLIDAY`. |
| fact_od | hour_sgt | int | Hour of day in Singapore time (SGT), 0–23; hour 7 means 07:00–07:59. |
| fact_od | mode | varchar | `BUS` or `TRAIN`. |
| fact_od | origin_code | varchar | Origin bus stop code (leading zeros preserved) or train station code. |
| fact_od | destination_code | varchar | Destination bus stop code or train station code. |
| fact_od | total_trips | bigint | Aggregate journeys for the row's month, day type, hour, origin and destination. |
| fact_node | year_month | varchar | Month in `YYYY-MM` (partition key). |
| fact_node | day_type | varchar | `WEEKDAY` or `WEEKENDS/HOLIDAY`. |
| fact_node | hour_sgt | int | Hour of day in SGT, 0–23. |
| fact_node | mode | varchar | `BUS` or `TRAIN`. |
| fact_node | node_code | varchar | Bus stop code or train station code. |
| fact_node | tap_in | bigint | Tap-in (entry) volume at the node. |
| fact_node | tap_out | bigint | Tap-out (exit) volume at the node. |
| dim_node | mode | varchar | `BUS` or `TRAIN`; part of the node key. |
| dim_node | node_code | varchar | Code exactly as it appears in the fact tables. |
| dim_node | node_name | varchar | Stop description or station name. |
| dim_node | area_id | varchar (nullable) | URA MP2019 planning area code; null when unmapped. |
| dim_node | lat | double (nullable) | WGS84 latitude of the bus stop or a reviewed station reference point. |
| dim_node | lon | double (nullable) | WGS84 longitude. |
| dim_node | mapping_status | varchar | `mapped`, `reviewed`, `ambiguous` or `unknown`. |
| dim_node | cbd_demo | boolean (nullable) | True if the node maps to the demo CBD; null if unmapped. |
| dim_area | area_id | varchar | URA planning area code. |
| dim_area | area_name | varchar | URA planning area name in upper case. |
| dim_area | region_name | varchar | URA region name. |
| dim_area | boundary_version | varchar | `URA-MP2019`. |
| dim_calendar | year_month | varchar | Month `YYYY-MM`. |
| dim_calendar | day_type | varchar | `WEEKDAY` or `WEEKENDS/HOLIDAY`. |
| dim_calendar | day_count | int | Number of calendar days in the bucket for the month. |
| dim_calendar | calendar_version | varchar | Holiday calendar version used. |
| dim_station_alias | alias | varchar | Alternative station label. |
| dim_station_alias | node_code | varchar | Train station code. |
| dim_station_alias | source | varchar | Origin of the alias. |
