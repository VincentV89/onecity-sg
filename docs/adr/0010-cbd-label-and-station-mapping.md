# ADR-0010 CBD label verification and exit-based station area mapping

## Context
specs/04 defines the demo CBD as `area_name = 'DOWNTOWN CORE'` and forbids treating exit centroids as
entrances. Train station codes have no coordinates in the LTA code list.

## Decision
- The label was verified against the live data.gov.sg MP2019 "No Sea" planning-area GeoJSON: 55 areas,
  `DOWNTOWN CORE` present with code `DT`, WGS84 lon/lat. `AreaIndex` refuses a source without that label.
- A station's area is derived from all of its LTA MRT exit points. It is `mapped` only if every exit lies
  strictly inside the same planning area. Otherwise it is `ambiguous` and left unknown unless a reviewed row
  exists in `pipelines/ingest/onecity_ingest/mappings/station_area_reviews.csv`. Composite interchange codes stay
  one node and map only if all components agree. Points on a boundary are ambiguous (tie rule).

## Consequences
On the public data, 184 of 213 station codes map and 29 are ambiguous (for example Orchard, Outram Park,
Marina Bay, Little India). Trip-weighted TRAIN coverage may fall below 98% until an owner reviews them. In that
case Q01, Q27, Q28 and P03 are disabled with the reason shown. No review is fabricated by the factory.

## Alternatives rejected
Using the exit centroid or the majority of exits (unreviewed inference), and the station footprint shapefile
(SVY21, also unreviewed).

## Evidence
PREFLIGHT.md PF15 and PF16 (`docs/evidence/preflight.json`), `tests/unit/test_ingest_qa_geo.py`.
