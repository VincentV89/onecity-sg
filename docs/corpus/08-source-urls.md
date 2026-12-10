# Sources and licences — release {{release_id}}

| Source | URL | Used for |
|---|---|---|
| LTA DataMall dynamic datasets (Passenger Volume by OD Bus Stops, OD Train Stations, Bus Stops, Train Stations) | https://datamall.lta.gov.sg/content/datamall/en/dynamic-data.html | fact_od, fact_node |
| LTA DataMall BusStops API | https://datamall2.mytransport.sg/ltaodataservice/BusStops | dim_node (bus) |
| LTA DataMall static data (Train Station Codes and Chinese Names) | https://datamall.lta.gov.sg/content/datamall/en/static-data.html | dim_node (train) |
| URA Master Plan 2019 Planning Area Boundary (No Sea), data.gov.sg | https://data.gov.sg/datasets/d_4765db0e87b9c86336792efe8a1f7a66/view | dim_area, area mapping |
| LTA MRT Station Exit, data.gov.sg | https://data.gov.sg/datasets/d_b39d3a0871985372d7e1637193335da5/view | train station area validation |

Licences: LTA DataMall terms of use and the Singapore Open Data Licence (data.gov.sg). See the release
manifest for retrieval timestamps, checksums and licence links per file.
{{source_rows}}
