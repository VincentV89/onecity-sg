# Coverage and limitations — release {{release_id}}

Months in this release: {{months_list}}. Only complete common months available for all four passenger
volume feeds were frozen. Months are chosen from actual availability, never inferred from today's date.

## Geographic mapping coverage (trip-weighted)
{{coverage_table}}

Geography questions must state the mapping coverage for the matching filter and the share of trips whose
origin or destination node is unknown. Unknown nodes are reported explicitly and never assigned an area.

## Known limitations
- Data are monthly aggregates by published day bucket and hour; there is no daily, minute-level or
  person-level detail, so questions about a specific date, a specific weekday, unique individuals or where
  people live cannot be answered from this release.
- Bus origin-destination data have no service or route attribution.
- Train station area mapping uses reviewed station exit locations; exits are not entrances and Euclidean
  distances are not walking distances.
- Weather, taxi availability and housing modules are optional and only appear when their validation gates
  pass; they are not part of this core release{{optional_note}}.
- Disabled evaluation material, if any: {{disabled_note}}
