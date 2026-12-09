# Dataset registry — OneCity SG release {{release_id}}

OneCity SG is an independent technology showcase. It is not an official government service and implies no
agency endorsement. All tables below live in the frozen Glue database `{{glue_database}}` (catalog
`AwsDataCatalog`). Release `{{release_id}}` covers the complete common months {{months_list}}
(latest complete common month M1 = {{M1}}, previous complete common month M0 = {{M0}}).
Dataset hash: `{{dataset_hash}}`.

## Fact tables

### fact_od — public transport origin-destination volumes
Source: LTA DataMall Passenger Volume by Origin Destination Bus Stops (`PV/ODBus`) and Passenger Volume by
Origin Destination Train Stations (`PV/ODTrain`). Grain: one row per year_month, day_type, hour_sgt, mode,
origin_code, destination_code. Measure: `total_trips`, a monthly aggregate count of journeys between an
origin and a destination node in that hour bucket. Bus rows are stop-to-stop pairs; they are not bus
services, routes or corridors. Train rows use published station codes, including composite interchange
codes such as `NS1/EW24`, which are kept exactly as published.

### fact_node — tap-in and tap-out volumes per node
Source: LTA DataMall Passenger Volume by Bus Stops (`PV/Bus`) and Passenger Volume by Train Stations
(`PV/Train`). Grain: one row per year_month, day_type, hour_sgt, mode, node_code. Measures: `tap_in`
(entries / boardings) and `tap_out` (exits / alightings). These are separate counts at a node; they are
not origin-destination journeys and must not be added together to estimate unique trips.

## Dimension tables

### dim_node — bus stops and train stations
One row per (mode, node_code) appearing in the fact tables. Bus stop names and coordinates come from the
LTA DataMall BusStops API. Train station names come from the LTA Train Station Codes and Chinese Names
file; station area mapping is validated with the data.gov.sg LTA MRT Station Exit points. `area_id` is the
URA Master Plan 2019 planning area of the node when it could be mapped unambiguously, otherwise null with
`mapping_status` set to `unknown` or `ambiguous`. `cbd_demo` is true when the node maps to the demo CBD
(see demo conventions), false when it maps elsewhere and null when the mapping is unknown.

### dim_area — URA Master Plan 2019 planning areas
One row per planning area: `area_id` (URA planning area code), `area_name` (as labelled in the source, for
example `DOWNTOWN CORE`), `region_name`, `boundary_version` (`URA-MP2019`). This boundary is used
consistently; it is not claimed to be the current statutory planning boundary.

### dim_calendar — day counts per month and published day type
One row per year_month and day_type with `day_count` from a verified public-holiday calendar
(`calendar_version`). Use only when a per-day average is explicitly requested and the calendar is marked
verified in the coverage document.

### dim_station_alias — station name aliases
Maps alternative station names or legacy labels (`alias`) to train `node_code` values with the `source` of
the alias. Not guaranteed unique; resolve ambiguity before joining.
