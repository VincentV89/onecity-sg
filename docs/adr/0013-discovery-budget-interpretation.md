# ADR-0013 Discovery budget applied per discover call, identically for both paths

## Context
specs/05 and specs/07 give "max 4 discovery calls, 8 chunks / 6000 evidence tokens" without saying whether the
chunk and token caps apply per call or per run.

## Decision
Each `discover` tool call returns at most 8 evidence records and 6000 tokens, and a run makes at most 4 calls.
The same `DiscoveryBudget.clip` and the same token counter are used for the baseline (Glue schema matches plus
BM25 chunks) and for Context (search results plus one traversal from the top table node). A Context `discover`
makes one SearchAgentContext call and one TraverseAgentContext call; both are counted and logged.

## Consequences
Both paths have the same evidence budget. The service-call counts per path are reported in `path_counters`.

## Alternatives rejected
A cumulative per-run cap (starves the 3rd and 4th calls in both modes alike, which only makes the
comparison less informative).
