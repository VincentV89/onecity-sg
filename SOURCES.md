# Official sources and verification notes (9 December 2026)
- AWS Context launch (GA regions, capabilities): https://aws.amazon.com/about-aws/whats-new/2026/12/aws-context-is-now-generally-available/
- Context retrieval primitives: https://docs.aws.amazon.com/context/latest/userguide/retrieving-context.html
- Search and traverse: https://docs.aws.amazon.com/context/latest/userguide/search-and-traverse.html
- MCP tool names and permissions: https://docs.aws.amazon.com/context/latest/userguide/mcp-server.html
- Athena DuckDB preview announcement: https://aws.amazon.com/about-aws/whats-new/2026/12/amazon-athena-now-powered-by-duckdb/ (vendor upper-bound claims are not benchmark evidence)
- Workgroup configuration: https://docs.aws.amazon.com/athena/latest/ug/duckdb-workgroups.html
- Query execution: https://docs.aws.amazon.com/athena/latest/ug/duckdb-query-execution.html
- Engine override and result reuse limitations: https://docs.aws.amazon.com/athena/latest/ug/duckdb-engine-override.html
- LTA dynamic datasets: https://datamall.lta.gov.sg/content/datamall/en/dynamic-data.html
- LTA API guide: https://datamall.lta.gov.sg/content/dam/datamall/datasets/LTA_DataMall_API_User_Guide.pdf (sections 2.4–2.8, Annex A/B; rolling three-month requests, monthly aggregate grain; guide versions may differ, verify live documentation at implementation)
- URA MP2019 boundary: https://data.gov.sg/datasets/d_4765db0e87b9c86336792efe8a1f7a66/view
- MRT exits: https://data.gov.sg/datasets/d_b39d3a0871985372d7e1637193335da5/view
- Rainfall: https://data.gov.sg/datasets/d_6580738cdd7db79374ed3152159fbd69/view
- Taxi availability: https://data.gov.sg/datasets/d_e25662f1a062dd046453926aa284ba64/view

Service documentation verified; actual AWS account access, LTA credentials, monthly files, licensing restrictions, geography coverage, data volumes and latency not verified. No API calls to user account made. Context custom ontology/automation and Athena preview features may have limitations; preflight required. No claim of measured improvement. Singapore transport data has monthly aggregate grain unlike NYC taxi trip-level data.
