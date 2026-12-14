# Results for the ESWC 2027 manuscript

## Cross-domain dataset construction

Both main runs reached 100 validated references and 200 context records. They reused sealed pilot references and formulations, then profiled 24 additional contracts per graph.

| Graph | Attempted pilot + new | Verified pilot + new | Admissible pilot + new | Exported references | Context records |
| --- | ---: | ---: | ---: | ---: | ---: |
| Nobel | 104 + 95 | 103 + 91 | 90 + 90 | 100 | 200 |
| Flight 2 | 136 + 108 | 136 + 105 | 136 + 105 | 100 | 200 |

## Cross-domain raw profiles

| Metric | Nobel | Flight 2 |
| --- | ---: | ---: |
| D01 | 3.690 | 3.960 |
| D02 | 26.605 | 18.944 |
| D03 | 18.659 | 14.114 |
| D04 | 125.620 | 73.560 |
| D05 | 2.150 | 2.170 |
| D06 | 324.060 | 194.290 |
| D07 | 0.000 | 0.000 |
| D08 conditional macro | 0.432 [0.398, 0.479] | 0.247 [0.238, 0.276] |
| D09 (request 100) | 0.761 | 0.724 |

## Controllability raw profiles

| Metric | Chain-oriented unary | Relational | Balanced |
| --- | ---: | ---: | ---: |
| D01 | 2.890 | 4.150 | 3.430 |
| D02 | 17.930 | 47.330 | 45.236 |
| D03 | 8.322 | 25.492 | 19.507 |
| D04 | 25.200 | 104.980 | 117.010 |
| D05 | 1.000 | 2.020 | 1.620 |
| D06 | 73.650 | 201.170 | 197.580 |
| D07 | 0.000 | 0.000 | 0.000 |
| D08 conditional macro | 0.575 [0.427, 0.620] | 0.163 [0.146, 0.252] | 0.200 [0.176, 0.275] |
| D09 (request 100) | 0.709 | 0.699 | 0.686 |

D08 brackets give identification bounds. Resolved/eligible deletions were 217/226 for Nobel, 202/207 for Flight 2, and 102/123, 158/169 and 138/147 for the controlled configurations in table order. D07 is zero among eligible entries for accepted formulations under their recorded lexical configurations. Contexts may exceed the requested size to retain all evidence. The effective size table provides counts for both request strata.

## Controllability and feasibility

All three approved configurations met every marginal quota with zero error, each exporting 100 validated references and 200 context records. The original Simple request is infeasible in the sealed population. It requires 60 direct references within an entirely unary selection, but only 19 of the 24 direct references are unary. This independently establishes a 41-reference joint-capacity shortfall. The native solver reports indeterminate global feasibility and infeasibility within the verified pool.

| Pair | Shared references | Jaccard | Topology TV | Arity TV | Joint TV |
| --- | ---: | ---: | ---: | ---: | ---: |
| Chain-oriented unary / Relational | 10 | 0.053 | 0.70 | 0.60 | 0.90 |
| Chain-oriented unary / Balanced | 30 | 0.176 | 0.51 | 0.40 | 0.70 |
| Relational / Balanced | 65 | 0.481 | 0.20 | 0.20 | 0.35 |

TV denotes total variation on empirical distributions over distinct references. Topology-by-arity distances describe the realized joint distributions, while the solver controls the marginals.

## Instrumented wall times

| Execution | Nobel (s) | Flight 2 (s) |
| --- | ---: | ---: |
| Historical pilot | 187.07 | 63.03 |
| Incremental main | 275.97 | 99.46 |
| Sum of instrumented pilot and main runs | 463.04 | 162.49 |

The sum includes historical pilot export and metrics. It is an accounting total rather than the measured time of a full main run from scratch. Independent validation is nested within main export. The controlled datasets reuse an archived population and exclude its historical discovery and admission costs.

| Controlled phase (s) | Chain-oriented unary | Relational | Balanced |
| --- | ---: | ---: | ---: |
| Composition | 0.02 | 0.02 | 0.02 |
| Validation | 8.58 | 11.29 | 17.12 |
| Contextualization | 52.22 | 76.07 | 71.25 |
| Export | 4.88 | 13.16 | 13.04 |
| Metrics | 14.94 | 24.15 | 25.05 |

## OntoOmicsKG scalability

The full graph has 5,569,591 triples. The table separates the earlier canonicalization timeout, completed component-mode preflight, and confirmed discovery timeout.

| Experimental run | Stage | Wall (s) | Status |
| --- | --- | ---: | --- |
| legacy-canonicalization-run | Native RDF loading | 210.72 | Completed |
| legacy-canonicalization-run | Legacy canonicalization, elapsed in stage | 12,904.39 | Timeout |
| component-preflight-run | Native RDF loading | 244.63 | Completed |
| component-preflight-run | Partition / component canonicalization / reconstruction | 50.24 / 42.40 / 122.52 | Completed |
| component-preflight-run | Fingerprint / Matcher index / role index | 100.67 / 13.28 / 28.56 | Completed |
| bounded-discovery-run | Discovery worker | 300.87 | Timeout |

The legacy-canonicalization-run and component-preflight-run are verified from imported receipts. The bounded-discovery-run is documented by scientific-owner confirmation, with 300.67 s worker CPU, a reported aggregate peak of 21,252,513,792 bytes, and no memory-supervisor stop. No dataset was exported, so all OntoOmicsKG dataset metrics remain unavailable. These measurements do not establish end-to-end generation scalability or a canonicalization speedup factor.
