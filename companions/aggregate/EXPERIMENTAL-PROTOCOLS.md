# Experimental protocols for review

This release summary covers the frozen cross-domain design and the controlled Flight 2 comparison on ParaGraphQA 0.1.8. The aggregate companion's [manuscript results](RESULTS-FOR-MANUSCRIPT.md) and [captions](FIGURE-CAPTIONS.md) specify the populations with observations. It also reports bounded scalability stages separately. The design includes a conditional OntoOmicsKG arm. Its inclusion here records the design.

## Cross-domain design

Use authorized historical RDF snapshots and consistent canonicalization. Record input hashes and effective ontology and lexical lineage. Start with bounded discovery and a sealed catalogue, stratify contracts by family, relational arcs and projected arity, verify and profile capacity, and retain only exhaustive verified positive references. Seal the eligible population and controlled formulations before composition. The planned pilot requests 24 distinct references per KG and the main design 100, with one validated formulation per reference, at most two attempts and seed 42. Record deficits without substitution. Domain differences are descriptive.

Prioritize native RDF labels that resolve exactly by role. Keep dictionary overrides explicit for gaps or collisions. Keep the question, role bindings, RDF answer tuples and exhaustive evidence aligned. Build contexts with requests 30 and 100, depth one, seed 42 and equal weights for random, neighborhood, semantic and join strategies. Preserve evidence, source membership and answer tuples. Record effective sizes and deficits.

The frozen discovery limits include 5,000 centers, degree 48, 180,000 discovery operations and 300 seconds. The stratified recipe examines up to 256 patterns and 4,096 assignments and retains up to 64 contracts and 16 per pattern. Select up to 24 contract IDs in seeded round-robin order over family, arc count and arity. Within each stratum the frozen order uses the SHA-256 of compact JSON `[42,"contract",template_id]`; the stratum order uses `[42,"cell",stratum]`. Attempt up to eight anchors per contract, or one for a contract with no parameters. The verification limits include 2,500 oracle bindings, 2,500 answers, 12,000 evidence triples, a 4,000,000-byte graph allowance and 10 seconds per verification worker. Report timeouts and incomplete outcomes as such.

## Controlled composition

Flight 2 uses an archived pool of 1,279 verified positive references, 252 capacity profiles and one previously accepted formulation per reference. Allocate 100 with exact family and arity margins from the frozen designs. The following column sets give target family counts followed by arity margins.

| Design | Direct | Chain | Star | Tree | Cycle or triangle | Unary | Multiple columns |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Historical Simple | 60 | 30 | 10 | 0 | 0 | 100 | 0 |
| Relational | 0 | 20 | 30 | 30 | 20 | 40 | 60 |
| Balanced | 20 | 20 | 20 | 20 | 20 | 60 | 40 |
| Chain-oriented unary | 19 | 71 | 10 | 0 | 0 | 100 | 0 |

Historical Simple is infeasible in this pool because it requests 60 Direct unary references and has 19 available. Preserve joint counts and overlap as observations. Reverify selected references and formulations before export under the historical protocol, preserving identifiers, texts and any resulting deficits.

## Measurement

Apply the [frozen D01–D09 definitions](DATASET-PROFILING-PROTOCOL.md). D08 enumerates admissible single deletions, with seeded round-robin ordering over references and hashed ordering of deletion jobs within each reference. Use at most 10 seconds per worker within 600 seconds per pilot dataset or 1,800 seconds per main dataset, with at most 3,968 MiB per worker. Preserve conditional and complete estimates, identification bounds, coverages and unknowns. Use the actual size for D09 and keep the 100-request and 30-request strata separate. Record wall time, CPU and peak RSS by phase, including pre-processing separately from profile and reuse costs. Exclude source graphs, private question and answer records, prompts, sealed populations and individual evidence from this companion.
