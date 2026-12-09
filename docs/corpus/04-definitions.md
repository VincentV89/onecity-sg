# Definitions (semantic registry) — demo conventions, not government policy

- **trip_count** = `SUM(fact_od.total_trips)`. Records are monthly aggregates, not individual passenger
  journeys and not unique people. `COUNT(*)` counts aggregate rows, not trips.
- **Bus origin-destination** pairs are stop-to-stop. They carry no bus service number, route or corridor
  assignment.
- **tap_in / tap_out** are separate node counts. Use tap_in for entries or boardings and tap_out for exits or
  alightings. Do not add them to estimate unique trips.
- **morning_peak**: hours 7, 8 and 9 (07:00 inclusive to 10:00 exclusive SGT).
- **evening_peak**: hours 17, 18 and 19 (17:00 inclusive to 20:00 exclusive SGT).
- **weekday**: the published `WEEKDAY` bucket. **weekend**: the published `WEEKENDS/HOLIDAY` bucket. The
  data cannot isolate Saturdays, Sundays, public holidays or any individual calendar date.
- **Month total vs average per day**: totals are monthly sums for the bucket. A per-day average is allowed
  only with a verified `dim_calendar` day count.
- **inbound CBD**: the destination node maps to the demo CBD. **from outside the CBD** requires an origin that
  is mapped to an area outside the demo CBD (unknown origins are excluded and disclosed, never assumed).
  **outbound CBD**: the origin node maps to the demo CBD.
- **Origin area** is the boarding location of the journey, a proxy only. It is not the residence of the
  traveller.
- **interchange**: keep composite station codes exactly as published; do not explode them.
- **growth_pct** = `100 * (current - prior) / prior`; undefined if the prior value is zero or absent.
  Distinguish "not present" from zero. Compare complete common months only; if the prior month is missing,
  report the comparison as not comparable.
- **Ties**: rank ties are broken with a secondary lexicographic key (for example the code or name).
- **available taxi** (optional module): taxi supply observations, not demand or trips.
- No individual identifiers, incomes, exact days or minutes exist for the aggregated OD data. Weather
  relationships are descriptive and never causal.
